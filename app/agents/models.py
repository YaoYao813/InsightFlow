"""Contracts shared by the single agent, API and eval harness."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import ConfigDict, Field, model_validator

from app.context.models import ContextEvidence
from app.core.schemas import BaseSchema
from app.sql.executor import ColumnMeta

AgentStatus = Literal["success", "clarify", "refused", "error"]
AgentEventType = Literal[
    "status",
    "tool_call",
    "sql",
    "table",
    "citation",
    "message",
    "clarify",
    "refusal",
    "error",
]
IntentName = Literal["metric_query", "trend", "ranking", "comparison", "detail", "unknown"]


class TimeRange(BaseSchema):
    start: date
    end: date

    @model_validator(mode="after")
    def _ordered(self) -> TimeRange:
        if self.start > self.end:
            raise ValueError("time_range.start must be <= time_range.end")
        return self


class IntentResult(BaseSchema):
    """LLM-parsed intent. Unknown keys are ignored for model robustness."""

    model_config = ConfigDict(from_attributes=True, extra="ignore")

    intent: IntentName = "unknown"
    metrics: list[str] = Field(default_factory=list)
    time_range: TimeRange | None = None
    dimensions: list[str] = Field(default_factory=list)
    needs_clarification: bool = False
    clarification_question: str | None = None
    clarification_options: list[str] = Field(default_factory=list)


class Clarification(BaseSchema):
    question: str
    options: list[str] = Field(default_factory=list)


class Refusal(BaseSchema):
    reason: str
    suggestions: list[str] = Field(default_factory=list)


class AgentErrorInfo(BaseSchema):
    code: int = 5000
    message: str = "internal error"
    retryable: bool = False


class AgentEvent(BaseSchema):
    event: AgentEventType
    data: dict[str, Any] = Field(default_factory=dict)


class AgentOutcome(BaseSchema):
    question: str
    status: AgentStatus
    answer: str | None = None
    clarification: Clarification | None = None
    refusal: Refusal | None = None
    error: AgentErrorInfo | None = None
    sql: str | None = None
    tables: list[str] = Field(default_factory=list)
    columns: list[ColumnMeta] = Field(default_factory=list)
    rows: list[list[Any]] = Field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    limit_applied: int | None = None
    citations: list[ContextEvidence] = Field(default_factory=list)
    model: str | None = None
    prompt_version: str = "v1"
    prompt_tokens: int = 0
    completion_tokens: int = 0
    llm_calls: int = 0
    step_count: int = 0
    latency_ms: int = 0
    stage_timings: dict[str, int] = Field(default_factory=dict)
