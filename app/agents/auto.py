"""Per-question router: cheap single agent for lookups, multi for analysis.

`AGENT_MODE=auto` is the default. The router is deterministic and cheap: it
looks at business/analysis markers, follow-up history and metric names, then
sends the question to exactly one of the two existing runners. The chosen
runner still owns intent, SQL generation, SQL guard, execution and audit.
"""

from __future__ import annotations

import uuid
from typing import Any

from app.agents.base import AgentRunner, EventEmitter
from app.agents.models import AgentEvent, AgentOutcome
from app.agents.multi import MultiAgentRunner, should_use_multi
from app.agents.single import SingleAgentRunner
from app.core.auth import UserContext
from app.memory.models import MemorySnippet
from app.rag.retrieval import RagRetriever


async def _noop_emit(event: AgentEvent) -> None:
    return None


class AutoAgentRunner:
    """Route each question to the single or multi-agent pipeline."""

    def __init__(
        self,
        single: SingleAgentRunner,
        multi: MultiAgentRunner | None = None,
    ) -> None:
        self.single = single
        self.multi = multi or MultiAgentRunner(single)
        # The API/eval harness reads these from the runner.
        self.settings = single.settings
        self.executor = single.executor
        self.tools = single.tools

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
    ) -> AgentOutcome:
        emitter = emit or _noop_emit
        accessible = self.single.catalog.accessible_metrics(user.roles)
        metric_labels = {name: spec.display_name for name, spec in accessible.items()}
        use_multi = should_use_multi(question, history or [], metric_labels)
        await emitter(
            AgentEvent(
                event="status",
                data={
                    "stage": "routing",
                    "message": (
                        "已识别为分析型问题，使用多 Agent 拆分与综合"
                        if use_multi
                        else "使用单 Agent 快速回答"
                    ),
                },
            )
        )
        runner: AgentRunner = self.multi if use_multi else self.single
        return await runner.run(
            question,
            user,
            request_id=request_id,
            conversation_id=conversation_id,
            agent_run_id=agent_run_id,
            data_source_id=data_source_id,
            retriever=retriever,
            history=history,
            memories=memories,
            emit=emitter,
        )
