"""Build the bounded result snapshot stored with an agent run."""

from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import Any

from app.agents.models import AgentOutcome
from app.report.models import ReportCitation, ReportColumn, ReportSnapshot, ReportSpec
from app.report.selector import select_chart

MAX_SNAPSHOT_ROWS = 1000


def _sanitize(value: Any) -> Any:
    """Replace non-finite floats so the snapshot is valid JSON/JSONB."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, list):
        return [_sanitize(item) for item in value]
    if isinstance(value, dict):
        return {key: _sanitize(item) for key, item in value.items()}
    return value


def build_report_snapshot(
    outcome: AgentOutcome,
    *,
    max_rows: int = MAX_SNAPSHOT_ROWS,
) -> dict[str, Any] | None:
    """Return a JSON-ready snapshot for successful tabular outcomes.

    Only the executed result is stored; no prompt, token or PII beyond what the
    role already received is added. Rows above ``max_rows`` are dropped and the
    snapshot is marked truncated.
    """
    if outcome.status != "success" or not outcome.columns or not outcome.rows:
        return None

    payload = outcome.model_dump(mode="json")
    raw_rows = _sanitize(payload.get("rows") or [])
    stored_rows = raw_rows[:max_rows]
    snapshot = ReportSnapshot(
        question=outcome.question,
        answer=outcome.answer,
        sql=outcome.sql,
        tables=list(outcome.tables),
        columns=[
            ReportColumn(name=column["name"], type=column.get("type", "UNKNOWN"))
            for column in payload.get("columns", [])
        ],
        rows=stored_rows,
        row_count=len(stored_rows),
        truncated=bool(outcome.truncated or len(raw_rows) > max_rows),
        citations=[
            ReportCitation(
                title=citation.get("title", ""),
                source_type=citation.get("source_type", ""),
                snippet=citation.get("snippet", ""),
            )
            for citation in payload.get("citations", [])
        ],
        created_at=datetime.now(UTC),
    )
    return snapshot.model_dump(mode="json")


def snapshot_to_spec(snapshot: ReportSnapshot, *, run_id: str) -> ReportSpec:
    """Attach the deterministic chart decision and export timestamp."""
    return ReportSpec(
        **snapshot.model_dump(),
        run_id=run_id,
        chart=select_chart(snapshot.columns, snapshot.rows),
        exported_at=datetime.now(UTC),
    )
