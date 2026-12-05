"""LangGraph state for the single agent."""

from __future__ import annotations

from typing import Any, TypedDict

from app.agents.models import AgentErrorInfo, Clarification, IntentResult, Refusal
from app.context.models import AssembledContext, ContextEvidence
from app.rag.retrieval import RagHit
from app.sql.executor import QueryResult


class AgentState(TypedDict, total=False):
    request_id: str
    question: str
    user: Any
    context: AssembledContext
    precomputed_intent: IntentResult | None
    intent: IntentResult
    generation_context: AssembledContext
    candidate_sql: str | None
    validated_sql: str | None
    query_result: QueryResult | None
    tables: list[str]
    limit_applied: int | None
    last_failure: str | None
    answer: str | None
    citations: list[ContextEvidence]
    clarification: Clarification | None
    refusal: Refusal | None
    rag_hits: list[RagHit]
    error: AgentErrorInfo | None
    sql_attempts: int
    step_count: int
    model: str | None
    prompt_tokens: int
    completion_tokens: int
    llm_calls: int
