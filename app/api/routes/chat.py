"""Chat endpoint: SSE stream backed by the single-agent graph."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import Field
from sqlalchemy import select

from app.agents.models import AgentErrorInfo, AgentEvent, AgentOutcome
from app.api.deps import ChatUser, SessionDep, current_request_id
from app.core import metrics as runtime_metrics
from app.core.errors import (
    AppValidationError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
)
from app.core.logging import get_logger
from app.core.schemas import BaseSchema
from app.db.models import DataSource
from app.rag.retrieval import load_retriever
from app.report.snapshot import build_report_snapshot
from app.semantic.catalog import get_catalog

logger = get_logger(__name__)
router = APIRouter(prefix="/api/v1", tags=["chat"])


class ChatRequest(BaseSchema):
    message: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = Field(default=None, max_length=64)
    data_source: str | None = Field(default=None, max_length=64)
    metadata: dict[str, Any] | None = None


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


def _assistant_content(outcome: AgentOutcome) -> str:
    if outcome.status == "refused" and outcome.refusal is not None:
        return outcome.refusal.reason
    if outcome.status == "clarify" and outcome.clarification is not None:
        return outcome.clarification.question
    if outcome.status == "error" and outcome.error is not None:
        return outcome.error.message
    return outcome.answer or ""


async def _persist_outcome(
    *,
    conversation_repo,  # noqa: ANN001
    trace_repo,  # noqa: ANN001
    conversation_id: uuid.UUID,
    run_id: uuid.UUID,
    outcome: AgentOutcome,
) -> None:
    content = _assistant_content(outcome)
    if content:
        await conversation_repo.add_message(
            conversation_id,
            role="assistant",
            content=content,
            tokens=outcome.prompt_tokens + outcome.completion_tokens,
        )
    status = {
        "success": "success",
        "clarify": "clarify",
        "refused": "refused",
    }.get(outcome.status, "failed")
    try:
        snapshot = build_report_snapshot(outcome)
    except Exception:  # noqa: BLE001 - snapshot is an enhancement, never fail the run
        logger.exception("failed to build report snapshot")
        snapshot = None
    await trace_repo.finish_agent_run(
        run_id,
        status=status,
        answer=outcome.answer,
        error=outcome.error.message if outcome.error else None,
        latency_ms=outcome.latency_ms,
        step_count=outcome.step_count,
        prompt_tokens=outcome.prompt_tokens,
        completion_tokens=outcome.completion_tokens,
        model=outcome.model,
        result_snapshot=snapshot,
    )


@router.post("/chat")
async def chat(
    payload: ChatRequest,
    request: Request,
    user: ChatUser,
    session: SessionDep,
) -> StreamingResponse:
    """Run the single agent and stream status/sql/table/citation events."""
    settings = request.app.state.settings
    conversation_repo = request.app.state.conversation_repo
    trace_repo = request.app.state.trace_repo
    runner = request.app.state.agent_runner
    request_id = current_request_id() or f"req_{uuid.uuid4().hex[:16]}"

    decision = await request.app.state.rate_limiter.hit(
        f"if:rate:{user.id}:chat",
        settings.chat_rate_limit,
        settings.rate_limit_window_seconds,
    )
    if not decision.allowed:
        raise RateLimitError(
            "chat rate limit exceeded",
            retry_after=decision.retry_after,
        )

    data_source_name = payload.data_source or "local_duckdb"
    data_source = (
        await session.execute(select(DataSource).where(DataSource.name == data_source_name))
    ).scalar_one_or_none()
    if data_source is None or data_source.status != "active":
        raise NotFoundError(f"data source {data_source_name!r} not found")
    if data_source_name not in user.data_sources:
        raise PermissionDeniedError(f"role cannot access data source {data_source_name!r}")
    if not data_source.is_read_only:
        raise AppValidationError("data source is not read-only; refusing to query")

    conversation = await conversation_repo.get_or_create(
        user_id=user.id,
        conversation_id=payload.conversation_id,
        data_source_id=data_source.id,
        title=payload.message,
    )
    run_id = await trace_repo.create_agent_run(
        conversation_id=conversation.id,
        request_id=request_id,
        user_id=user.id,
        question=payload.message,
        model=settings.llm_model,
    )
    history_rows = await conversation_repo.recent_messages(conversation.id, limit=6)
    history = [{"role": message.role, "content": message.content} for message in history_rows]
    try:
        memories = await request.app.state.memory_repo.active_for_user(user.id)
    except Exception:  # noqa: BLE001 - memory is an enhancement
        logger.warning("failed to load memories", exc_info=True)
        memories = []
    try:
        retriever = await load_retriever(session, get_catalog(settings.semantic_dir), settings)
    except Exception:  # noqa: BLE001 - RAG is an enhancement; chat still works
        logger.warning("failed to load RAG index", exc_info=True)
        retriever = None
    await conversation_repo.add_message(conversation.id, role="user", content=payload.message)

    queue: asyncio.Queue[AgentEvent | None] = asyncio.Queue()
    holder: dict[str, AgentOutcome] = {}

    async def emit(event: AgentEvent) -> None:
        await queue.put(event)

    async def run_agent() -> None:
        outcome: AgentOutcome | None = None
        try:
            outcome = await runner.run(
                payload.message,
                user,
                request_id=request_id,
                conversation_id=str(conversation.id),
                agent_run_id=run_id,
                data_source_id=data_source.id,
                retriever=retriever,
                history=history,
                memories=memories,
                emit=emit,
            )
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - stream must always terminate cleanly
            logger.exception("agent run failed")
            outcome = AgentOutcome(
                question=payload.message,
                status="error",
                error=AgentErrorInfo(code=5000, message="internal agent error"),
            )
            await emit(AgentEvent(event="error", data=outcome.error.model_dump()))
        finally:
            if outcome is not None:
                holder["outcome"] = outcome
                runtime_metrics.record_agent_outcome(outcome)
                try:
                    await _persist_outcome(
                        conversation_repo=conversation_repo,
                        trace_repo=trace_repo,
                        conversation_id=conversation.id,
                        run_id=run_id,
                        outcome=outcome,
                    )
                except Exception:  # noqa: BLE001
                    logger.exception("failed to persist chat outcome")
            await queue.put(None)

    task = asyncio.create_task(run_agent())

    async def event_stream() -> AsyncIterator[str]:
        try:
            while True:
                event = await queue.get()
                if event is None:
                    break
                yield _sse(event.event, event.data)
            outcome = holder.get("outcome")
            if outcome is None:
                outcome = AgentOutcome(
                    question=payload.message,
                    status="error",
                    error=AgentErrorInfo(code=5000, message="agent produced no outcome"),
                )
                yield _sse("error", outcome.error.model_dump())
            yield _sse(
                "done",
                {
                    "conversation_id": str(conversation.id),
                    "request_id": request_id,
                    "run_id": str(run_id),
                    "latency_ms": outcome.latency_ms,
                    "status": outcome.status,
                    "stage_timings": outcome.stage_timings,
                },
            )
        except asyncio.CancelledError:
            task.cancel()
            try:
                await trace_repo.finish_agent_run(
                    run_id, status="failed", error="client disconnected"
                )
            except Exception:  # noqa: BLE001
                logger.exception("failed to record client disconnect")
            raise
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
