"""Runner contract shared by the single-agent and multi-agent pipelines."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from app.agents.models import AgentEvent, AgentOutcome
from app.core.auth import UserContext
from app.memory.models import MemorySnippet
from app.rag.retrieval import RagRetriever
from app.sql.executor import ReadOnlyExecutor
from app.tools.registry import ToolRegistry

EventEmitter = Callable[[AgentEvent], Awaitable[None]]


class AgentRunner(Protocol):
    """Minimal surface used by the API and evaluation harnesses."""

    settings: Any
    executor: ReadOnlyExecutor
    tools: ToolRegistry

    async def run(
        self,
        question: str,
        user: UserContext,
        *,
        request_id: str,
        conversation_id: str | None = None,
        agent_run_id: uuid.UUID | None = None,
        data_source_id: uuid.UUID | None = None,
        retriever: RagRetriever | None = None,
        history: list[dict[str, Any]] | None = None,
        memories: list[MemorySnippet] | None = None,
        emit: EventEmitter | None = None,
    ) -> AgentOutcome: ...
