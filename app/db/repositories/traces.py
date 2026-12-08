"""Agent run and tool call trace persistence."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AgentRun, ToolCall

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


class TraceRepository:
    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    async def create_agent_run(
        self,
        *,
        conversation_id: uuid.UUID | None,
        request_id: str,
        user_id: uuid.UUID | None,
        question: str,
        model: str | None,
    ) -> uuid.UUID:
        async with self._session_factory() as session:
            row = AgentRun(
                conversation_id=conversation_id,
                request_id=request_id[:64],
                user_id=user_id,
                question=question,
                status="running",
                model=model,
            )
            session.add(row)
            await session.commit()
            return row.id

    async def finish_agent_run(
        self,
        run_id: uuid.UUID,
        *,
        status: str,
        answer: str | None = None,
        error: str | None = None,
        latency_ms: int | None = None,
        step_count: int = 0,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        model: str | None = None,
        result_snapshot: dict[str, Any] | None = None,
    ) -> None:
        async with self._session_factory() as session:
            row = await session.get(AgentRun, run_id)
            if row is None:
                return
            row.status = status
            row.answer = answer
            row.error = error
            row.latency_ms = latency_ms
            row.step_count = step_count
            row.prompt_tokens = prompt_tokens
            row.completion_tokens = completion_tokens
            row.result_snapshot = result_snapshot
            if model:
                row.model = model
            await session.commit()

    async def record_tool_call(
        self,
        *,
        agent_run_id: uuid.UUID | None,
        tool_name: str,
        arguments: dict[str, Any],
        success: bool,
        error: str | None,
        latency_ms: int,
        result_summary: str | None,
    ) -> None:
        async with self._session_factory() as session:
            session.add(
                ToolCall(
                    agent_run_id=agent_run_id,
                    tool_name=tool_name,
                    arguments=arguments,
                    result_summary=result_summary,
                    success=success,
                    error=error,
                    latency_ms=latency_ms,
                )
            )
            await session.commit()
