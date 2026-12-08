"""Report snapshots serialize executed results without extra data."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.agents.models import AgentOutcome
from app.report.models import ReportSnapshot
from app.report.snapshot import build_report_snapshot, snapshot_to_spec
from app.sql.executor import ColumnMeta


def _outcome(**overrides) -> AgentOutcome:
    payload = {
        "question": "各渠道 GMV",
        "status": "success",
        "answer": "抖音最高",
        "sql": "SELECT channel_name, SUM(pay_amount) AS gmv FROM fact_order GROUP BY 1",
        "tables": ["fact_order"],
        "columns": [
            ColumnMeta(name="channel_name", type="VARCHAR"),
            ColumnMeta(name="gmv", type="DECIMAL(18,2)"),
            ColumnMeta(name="order_date_key", type="DATE"),
        ],
        "rows": [["抖音", Decimal("120000.50"), date(2025, 11, 1)]],
        "row_count": 1,
    }
    payload.update(overrides)
    return AgentOutcome(**payload)


def test_build_snapshot_serializes_warehouse_values() -> None:
    snapshot = build_report_snapshot(_outcome())
    assert snapshot is not None
    report = ReportSnapshot.model_validate(snapshot)
    assert report.columns[1].name == "gmv"
    assert report.rows[0][1] == "120000.50"
    assert report.rows[0][2] == "2025-11-01"
    assert report.row_count == 1
    assert report.truncated is False


def test_build_snapshot_truncates_rows() -> None:
    outcome = _outcome(rows=[["抖音", Decimal("1.00"), date(2025, 11, 1)]] * 5, row_count=5)
    snapshot = build_report_snapshot(outcome, max_rows=3)
    assert snapshot is not None
    report = ReportSnapshot.model_validate(snapshot)
    assert report.row_count == 3
    assert report.truncated is True


def test_non_tabular_outcome_has_no_snapshot() -> None:
    assert build_report_snapshot(_outcome(status="clarify", rows=[], columns=[])) is None
    assert build_report_snapshot(_outcome(status="refused")) is None


def test_snapshot_to_spec_adds_deterministic_chart() -> None:
    outcome = _outcome(
        rows=[
            ["抖音", Decimal("120000.50"), date(2025, 11, 1)],
            ["天猫", Decimal("90000.00"), date(2025, 11, 2)],
        ],
        row_count=2,
    )
    snapshot = ReportSnapshot.model_validate(build_report_snapshot(outcome))
    spec = snapshot_to_spec(snapshot, run_id="run-1")
    assert spec.run_id == "run-1"
    assert spec.chart.kind == "bar"
    assert spec.chart.points[0].value == 120000.5
