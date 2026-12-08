"""Pydantic contracts for deterministic report rendering.

The report is derived from the executed result only. No LLM writes narrative
text here; the answer comes from the agent, and the chart/table structure comes
from :mod:`app.report.selector`.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from app.core.schemas import BaseSchema

ChartKind = Literal["stat", "line", "bar", "table"]


class ReportColumn(BaseSchema):
    name: str
    type: str = "UNKNOWN"


class ChartPoint(BaseSchema):
    """One render-ready chart point. Values are display-only floats."""

    label: str
    value: float


class ChartSpec(BaseSchema):
    kind: ChartKind
    title: str
    reason: str
    x_name: str | None = None
    y_name: str | None = None
    is_rate: bool = False
    points: list[ChartPoint] = Field(default_factory=list)


class ReportCitation(BaseSchema):
    title: str = ""
    source_type: str = ""
    snippet: str = ""


class ReportSnapshot(BaseSchema):
    """The bounded result persisted with an agent run for later export."""

    version: str = "v1"
    question: str
    answer: str | None = None
    sql: str | None = None
    tables: list[str] = Field(default_factory=list)
    columns: list[ReportColumn] = Field(default_factory=list)
    rows: list[list[Any]] = Field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    citations: list[ReportCitation] = Field(default_factory=list)
    created_at: datetime


class ReportSpec(ReportSnapshot):
    run_id: str
    chart: ChartSpec
    exported_at: datetime
