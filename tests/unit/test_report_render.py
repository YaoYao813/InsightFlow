"""XLSX/PDF renderers stay deterministic and safe."""

from __future__ import annotations

from datetime import UTC, datetime
from io import BytesIO

from openpyxl import load_workbook

from app.report.models import ReportCitation, ReportColumn, ReportSpec
from app.report.render_pdf import render_pdf
from app.report.render_xlsx import render_xlsx
from app.report.selector import select_chart


def _spec(
    *,
    columns: list[ReportColumn] | None = None,
    rows: list[list[object]] | None = None,
    answer: str = "抖音 GMV 最高。",
    sql: str = "SELECT channel_name, SUM(pay_amount) AS gmv FROM fact_order GROUP BY 1",
    citations: list[ReportCitation] | None = None,
) -> ReportSpec:
    columns = columns or [
        ReportColumn(name="channel_name", type="VARCHAR"),
        ReportColumn(name="gmv", type="DECIMAL(18,2)"),
        ReportColumn(name="refund_rate", type="DOUBLE"),
    ]
    rows = rows or [["抖音", "120000.50", "0.031"], ["天猫", "90000.00", "0.045"]]
    return ReportSpec(
        question="各渠道 GMV 和退款率",
        answer=answer,
        sql=sql,
        tables=["fact_order"],
        columns=columns,
        rows=rows,
        row_count=len(rows),
        citations=citations or [],
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        run_id="00000000-0000-0000-0000-000000000001",
        chart=select_chart(columns, rows),
        exported_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


def test_xlsx_has_summary_data_chart_and_sql() -> None:
    payload = render_xlsx(_spec())
    assert payload[:2] == b"PK"

    workbook = load_workbook(BytesIO(payload))
    assert workbook.sheetnames == ["摘要", "数据", "_chart_data", "图表", "SQL"]
    assert [cell.value for cell in workbook["数据"][1]] == ["渠道", "GMV", "退款率"]
    assert workbook["数据"]["B2"].value == 120000.5
    assert workbook["数据"]["B2"].number_format == "#,##0.00"
    assert workbook["数据"]["C2"].number_format == "0.00%"
    assert workbook["数据"].freeze_panes == "A2"
    assert workbook["_chart_data"].sheet_state == "hidden"


def test_xlsx_stat_has_no_chart_sheet() -> None:
    spec = _spec(
        columns=[ReportColumn(name="order_count", type="BIGINT")],
        rows=[[261]],
    )
    workbook = load_workbook(BytesIO(render_xlsx(spec)))
    assert "图表" not in workbook.sheetnames
    assert workbook["摘要"]["B11"].value == 261


def test_xlsx_escapes_formula_injection() -> None:
    spec = _spec(
        columns=[
            ReportColumn(name="channel_name", type="VARCHAR"),
            ReportColumn(name="gmv", type="DECIMAL(18,2)"),
        ],
        rows=[["=1+1", "10.00"]],
    )
    workbook = load_workbook(BytesIO(render_xlsx(spec)))
    assert workbook["数据"]["A2"].value == "'=1+1"


def test_pdf_is_valid_and_handles_cjk() -> None:
    payload = render_pdf(_spec())
    assert payload.startswith(b"%PDF-")
    assert len(payload) > 1000


def test_pdf_handles_wide_tables_and_citations() -> None:
    columns = [ReportColumn(name=f"c{index}", type="VARCHAR") for index in range(8)]
    rows = [[f"值{index}" for index in range(8)]]
    spec = _spec(
        columns=columns,
        rows=rows,
        answer="宽表结论",
        citations=[
            ReportCitation(title="GMV 口径", source_type="metric", snippet="GMV = 支付金额")
        ],
    )
    payload = render_pdf(spec)
    assert payload.startswith(b"%PDF-")
