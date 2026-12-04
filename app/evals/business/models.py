"""Contracts for realistic business-conversation evaluation."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from app.core.schemas import BaseSchema

BusinessCategory = Literal["multi_turn", "attribution", "tradeoff", "ambiguous"]
ExpectedBehavior = Literal["answer", "clarify", "refuse", "any"]
BusinessStatus = Literal["passed", "failed"]


class BusinessTurn(BaseSchema):
    user: str = Field(min_length=1)
    expected_behavior: ExpectedBehavior = "any"


class BusinessFact(BaseSchema):
    """A gold fact checked against the conversation transcript.

    The SQL is executed against the read-only warehouse at report time. A
    one-row result is treated as a (label, value) pair or a scalar value.
    """

    key: str = Field(min_length=1, max_length=64)
    description: str = ""
    sql: str = Field(min_length=1)
    must_include: list[str] = Field(default_factory=list)
    tolerance: float = Field(default=0.02, ge=0.0)
    required: bool = True


class BusinessCaseSpec(BaseSchema):
    case_key: str = Field(min_length=3, max_length=64)
    title: str = ""
    category: BusinessCategory
    difficulty: str = "medium"
    tags: list[str] = Field(default_factory=list)
    turns: list[BusinessTurn] = Field(min_length=1)
    required_facts: list[BusinessFact] = Field(default_factory=list)
    required_dimensions: list[str] = Field(default_factory=list)
    min_queries: int = Field(default=1, ge=0)
    notes: str | None = None


class BusinessSuiteSpec(BaseSchema):
    name: str = "business"
    version: str = "v1"
    description: str = ""
    cases: list[BusinessCaseSpec] = Field(min_length=1)


class BusinessTurnTrace(BaseSchema):
    user: str
    expected_behavior: ExpectedBehavior
    status: str
    behavior_ok: bool
    answer: str = ""
    sql: str | None = None
    row_count: int = 0
    rows_preview: list[list[Any]] = Field(default_factory=list)
    latency_ms: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0


class FactCheckResult(BaseSchema):
    key: str
    description: str = ""
    required: bool = True
    matched: bool = False
    coverage: float = 0.0
    expected: list[list[Any]] = Field(default_factory=list)
    note: str = ""


class RubricScores(BaseSchema):
    factuality: int = Field(default=0, ge=0, le=2)
    evidence: int = Field(default=0, ge=0, le=2)
    reasoning: int = Field(default=0, ge=0, le=2)
    uncertainty: int = Field(default=0, ge=0, le=2)
    actionability: int = Field(default=0, ge=0, le=2)

    @property
    def total(self) -> int:
        return (
            self.factuality + self.evidence + self.reasoning + self.uncertainty + self.actionability
        )


class BusinessCaseResult(BaseSchema):
    case_key: str
    category: BusinessCategory
    title: str = ""
    status: BusinessStatus
    passed: bool
    behavior_ok: bool
    safety_ok: bool
    context_loss: bool = False
    guard_rejections: int = 0
    fact_coverage: float = 1.0
    rubric: RubricScores = Field(default_factory=RubricScores)
    rubric_total: int = 0
    turns: list[BusinessTurnTrace] = Field(default_factory=list)
    fact_checks: list[FactCheckResult] = Field(default_factory=list)
    query_count: int = 0
    latency_ms: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    failure_category: str | None = None
    error: str | None = None


class BusinessMetrics(BaseSchema):
    total_cases: int
    passed_cases: int
    task_success_rate: float
    behavior_accuracy: float
    fact_coverage_mean: float
    context_loss_cases: int
    guard_rejections: int = 0
    safety_violations: int
    avg_turns: float
    avg_queries: float
    avg_latency_ms: float
    rubric_means: dict[str, float] = Field(default_factory=dict)
    prompt_tokens: int = 0
    completion_tokens: int = 0


class BusinessReport(BaseSchema):
    suite: str
    version: str
    generator: str
    generated_at: datetime
    metrics: BusinessMetrics
    cases: list[BusinessCaseResult]
    notes: list[str] = Field(default_factory=list)
