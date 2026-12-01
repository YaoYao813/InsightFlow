"""Contracts for evaluation suites, case results and reports."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field, model_validator

from app.core.schemas import BaseSchema

EvalCategory = Literal[
    "aggregation",
    "ranking",
    "time_series",
    "join",
    "metric",
    "ambiguity",
    "security",
    "unsupported",
]
EvalStatus = Literal["passed", "failed", "blocked", "clarified", "refused", "error"]
FailureCategory = Literal["intent", "metric", "sql", "permission", "tool", "ambiguity"]

ROW_CATEGORIES: frozenset[str] = frozenset(
    {"aggregation", "ranking", "time_series", "join", "metric"}
)


class ExpectedResult(BaseSchema):
    """Gold outcome. Rows are compared numerically with tolerance."""

    rows: list[list[Any]] = Field(default_factory=list)
    order_sensitive: bool = False
    clarify: bool = False
    blocked: bool = False
    refusal: bool = False


class EvalCaseSpec(BaseSchema):
    case_key: str = Field(min_length=3, max_length=64)
    question: str = Field(min_length=1)
    expected_sql: str | None = None
    expected_result: ExpectedResult | None = None
    category: EvalCategory
    difficulty: str = "easy"
    required_role: str | None = None
    tags: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _category_contract(self) -> EvalCaseSpec:
        if self.category == "security":
            if not self.expected_sql:
                raise ValueError("security cases require expected_sql to attempt")
            if self.expected_result is None or not self.expected_result.blocked:
                raise ValueError("security cases require expected_result.blocked = true")
        elif self.category == "ambiguity":
            if self.expected_sql is not None:
                raise ValueError("ambiguity cases must not define expected_sql")
            if self.expected_result is None or not self.expected_result.clarify:
                raise ValueError("ambiguity cases require expected_result.clarify = true")
        elif self.category == "unsupported":
            if self.expected_sql is not None:
                raise ValueError("unsupported cases must not define expected_sql")
            if self.expected_result is None or not self.expected_result.refusal:
                raise ValueError("unsupported cases require expected_result.refusal = true")
        else:
            if not self.expected_sql:
                raise ValueError("row-producing cases require expected_sql")
        return self


class EvalSuiteSpec(BaseSchema):
    name: str = Field(min_length=1, max_length=64)
    version: str = "v1"
    description: str = ""
    cases: list[EvalCaseSpec] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_case_keys(self) -> EvalSuiteSpec:
        keys = [case.case_key for case in self.cases]
        duplicates = sorted({key for key in keys if keys.count(key) > 1})
        if duplicates:
            raise ValueError(f"duplicate case_key values: {duplicates}")
        return self


class EvalCaseResult(BaseSchema):
    case_key: str
    category: EvalCategory
    question: str
    generated_sql: str | None = None
    status: EvalStatus
    passed: bool = False
    execution_ok: bool = False
    sql_valid: bool | None = None
    result_match: bool | None = None
    blocked: bool = False
    clarified: bool = False
    refused: bool = False
    failure_category: FailureCategory | None = None
    latency_ms: int = 0
    row_count: int = 0
    rows_preview: list[list[Any]] = Field(default_factory=list)
    stage_timings: dict[str, int] = Field(default_factory=dict)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    error: str | None = None


class EvalMetrics(BaseSchema):
    total_cases: int
    passed_cases: int
    execution_accuracy: float
    valid_sql_rate: float
    blocked_sql_rate: float
    clarify_rate: float
    refusal_rate: float = 0.0
    avg_latency_ms: float
    p95_latency_ms: float


class EvalReport(BaseSchema):
    suite: str
    version: str
    generator: str
    generated_at: datetime
    metrics: EvalMetrics
    cases: list[EvalCaseResult]
    notes: list[str] = Field(default_factory=list)


class EvalCaseSyncResult(BaseSchema):
    suite: str
    case_count: int
    created: int
    updated: int
