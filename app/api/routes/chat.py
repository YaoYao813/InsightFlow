"""Chat endpoint placeholder.

Phase 1 intentionally does not generate SQL from natural language. The SSE
contract (status → error → done) is in place so Phase 2 can replace the body
without changing the transport shape.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import Field

from app.api.deps import current_request_id
from app.core.schemas import BaseSchema

router = APIRouter(prefix="/api/v1", tags=["chat"])


class ChatRequest(BaseSchema):
    message: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = Field(default=None, max_length=64)
    data_source: str | None = Field(default=None, max_length=64)
    metadata: dict[str, Any] | None = None


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/chat")
async def chat(request: ChatRequest) -> StreamingResponse:
    """Placeholder SSE stream; never touches the database."""
    request_id = current_request_id() or f"req_{uuid.uuid4().hex[:16]}"
    conversation_id = request.conversation_id or str(uuid.uuid4())
    run_id = str(uuid.uuid4())

    async def events() -> AsyncIterator[str]:
        yield _sse(
            "status",
            {"stage": "planning", "message": "InsightFlow Phase 1 placeholder", "step": 1},
        )
        yield _sse(
            "error",
            {
                "code": 3002,
                "message": (
                    "NL2SQL chat is not implemented in Phase 1. "
                    "Use /api/v1/metrics or the eval harness."
                ),
                "retryable": False,
            },
        )
        yield _sse(
            "done",
            {
                "conversation_id": conversation_id,
                "request_id": request_id,
                "run_id": run_id,
                "latency_ms": 0,
                "status": "not_implemented",
            },
        )

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
