"""Deterministic XLSX renderer for an executed analysis result."""

from __future__ import annotations

import io
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.chart.label import DataLabelList
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.report.models import ChartSpec, ReportColumn, ReportSpec
from app.report.selector import (
    display_name,
    is_count_name,
    is_money_name,
    is_rate_name,
    to_number,
)

SHANGHAI_TZ = timezone(timedelta(hours=8))
_MAX_EXCEL_ROWS = 1000
_HEADER_FILL = PatternFill("solid", fgColor="1F4E79")
_HEADER_FONT = Font(bold=True, color="FFFFFF")
_TITLE_FONT = Font(bold=True, size=16, color="1F4E79")
_KEY_FONT = Font(bold=True)


def _safe_text(value: Any) -> str:
    """Prevent spreadsheet formula injection in text cells."""
    text = str(value)
    if text.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + text
    return text


def _coerce_cell(value: Any, column: ReportColumn) -> Any:
    if value is None:
        return None
    upper = column.type.upper()
    if isinstance(value, str):
        if any(hint in upper for hint in ("INT", "DECIMAL", "NUMERIC", "DOUBLE", "FLOAT", "REAL")):
            number = to_number(value)
            return number if number is not None else _safe_text(value)
        if upper.startswith(("TIMESTAMP", "DATETIME")):
            try:
                return datetime.fromisoformat(value)
            except ValueError:
                return value
        if upper.startswith("DATE"):
            try:
                return date.fromisoformat(value)
            except ValueError:
                return value
        return _safe_text(value)
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (int, float, bool, date, datetime)):
        return value
    return _safe_text(value)


def _number_format(column: ReportColumn) -> str | None:
    if is_rate_name(column.name):
        return "0.00%"
    if is_money_name(column.name):
        return "#,##0.00"
    if is_count_name(column.name):
        return "#,##0"
    if any(hint in column.type.upper() for hint in ("INT", "DECIMAL", "NUMERIC", "DOUBLE")):
        return "#,##0.00"
    return None


def _write_kv(
    sheet,  # noqa: ANN001
    row: int,
    key: str,
    value: Any,
    *,
    value_font: Font | None = None,
    number_format: str | None = None,
    merge_to: int = 6,
) -> None:
    sheet.cell(row=row, column=1, value=key).font = _KEY_FONT
    cell = sheet.cell(row=row, column=2, value=value)
    cell.alignment = Alignment(vertical="top", wrap_text=True)
    if value_font is not None:
        cell.font = value_font
    if number_format is not None:
        cell.number_format = number_format
    if merge_to > 2:
        sheet.merge_cells(start_row=row, start_column=2, end_row=row, end_column=merge_to)


def _add_summary(wb: Workbook, report: ReportSpec) -> None:
    sheet = wb.active
    sheet.title = "摘要"
    sheet.column_dimensions["A"].width = 14
    for column in ("B", "C", "D", "E", "F"):
        sheet.column_dimensions[column].width = 20

    sheet["A1"] = "InsightFlow 经营分析报告"
    sheet["A1"].font = _TITLE_FONT
    sheet.merge_cells("A1:F1")
    sheet["A1"].alignment = Alignment(vertical="center")
    sheet.row_dimensions[1].height = 26

    _write_kv(sheet, 3, "问题", report.question)
    _write_kv(sheet, 4, "结论", report.answer or "—")
    _write_kv(sheet, 5, "运行 ID", report.run_id)
    _write_kv(
        sheet,
        6,
        "生成时间",
        report.exported_at.astimezone(SHANGHAI_TZ).strftime("%Y-%m-%d %H:%M:%S"),
    )
    _write_kv(
        sheet,
        7,
        "结果行数",
        f"{report.row_count}{'（已截断）' if report.truncated else ''}",
    )
    _write_kv(sheet, 8, "图表", f"{report.chart.title}｜{report.chart.reason}")

    answer_length = len(report.answer or "")
    sheet.row_dimensions[4].height = min(120, max(18, 15 * (answer_length // 48 + 1)))

    if report.chart.kind == "stat" and report.chart.points:
        point = report.chart.points[0]
        _write_kv(sheet, 10, "指标", report.chart.y_name or report.chart.title)
        value_cell = sheet.cell(row=11, column=2, value=point.value)
        value_cell.font = Font(bold=True, size=20, color="1F4E79")
        if report.chart.is_rate:
            value_cell.number_format = "0.00%"
        elif report.chart.y_name:
            value_cell.number_format = _number_format(
                ReportColumn(name=report.chart.y_name, type="DECIMAL")
            )
        sheet.merge_cells("B11:F11")


def _add_data(wb: Workbook, report: ReportSpec) -> None:
    sheet = wb.create_sheet("数据")
    columns = report.columns
    sheet.append([display_name(column.name) for column in columns])
    for cell, column in zip(sheet[1], columns, strict=True):
        cell.comment = Comment(column.name, "InsightFlow")
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for row in report.rows[:_MAX_EXCEL_ROWS]:
        sheet.append(
            [
                _coerce_cell(row[index] if index < len(row) else None, column)
                for index, column in enumerate(columns)
            ]
        )

    for row in sheet.iter_rows(min_row=2, max_row=sheet.max_row, max_col=len(columns)):
        for cell, column in zip(row, columns, strict=True):
            number_format = _number_format(column)
            if number_format and isinstance(cell.value, (int, float)):
                cell.number_format = number_format
            cell.alignment = Alignment(vertical="top", wrap_text=False)

    sheet.freeze_panes = "A2"
    if report.rows:
        sheet.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{sheet.max_row}"

    for index, _column in enumerate(columns, start=1):
        samples = [
            str(sheet.cell(row=row, column=index).value or "")
            for row in range(1, min(sheet.max_row, 200) + 1)
        ]
        width = min(42, max(10, max((len(sample) for sample in samples), default=10) + 2))
        sheet.column_dimensions[get_column_letter(index)].width = width


def _add_chart(wb: Workbook, chart: ChartSpec) -> None:
    if chart.kind not in ("bar", "line") or not chart.points:
        return

    data = wb.create_sheet("_chart_data")
    data.sheet_state = "hidden"
    data.append([chart.x_name or "类别", chart.y_name or "数值"])
    for point in chart.points:
        data.append([point.label, point.value])

    sheet = wb.create_sheet("图表")
    chart_obj = BarChart() if chart.kind == "bar" else LineChart()
    chart_obj.title = chart.title
    chart_obj.style = 10 if chart.kind == "bar" else 12
    chart_obj.height = 12
    chart_obj.width = 24

    data_ref = Reference(data, min_col=2, min_row=1, max_row=len(chart.points) + 1)
    categories = Reference(data, min_col=1, min_row=2, max_row=len(chart.points) + 1)
    chart_obj.add_data(data_ref, titles_from_data=True)
    chart_obj.set_categories(categories)

    if chart.kind == "bar":
        chart_obj.type = "bar"
        chart_obj.legend = None
        chart_obj.x_axis.title = chart.y_name
        chart_obj.y_axis.title = chart.x_name
        chart_obj.dataLabels = DataLabelList()
        chart_obj.dataLabels.showVal = True
    else:
        chart_obj.x_axis.title = chart.x_name
        chart_obj.y_axis.title = chart.y_name
    chart_obj.x_axis.delete = False
    chart_obj.y_axis.delete = False
    sheet.add_chart(chart_obj, "A1")


def _add_sql(wb: Workbook, report: ReportSpec) -> None:
    if not report.sql:
        return
    sheet = wb.create_sheet("SQL")
    sheet["A1"] = "SQL（已通过治理的只读查询）"
    sheet["A1"].font = _KEY_FONT
    sheet["A2"] = _safe_text(report.sql)
    sheet["A2"].alignment = Alignment(wrap_text=True, vertical="top")
    sheet.column_dimensions["A"].width = 120
    sheet.row_dimensions[2].height = min(320, 15 * (len(report.sql) // 90 + 1))


def _add_citations(wb: Workbook, report: ReportSpec) -> None:
    if not report.citations:
        return
    sheet = wb.create_sheet("引用")
    sheet.append(["来源", "类型", "片段"])
    for cell in sheet[1]:
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
    for citation in report.citations:
        sheet.append(
            [
                _safe_text(citation.title),
                _safe_text(citation.source_type),
                _safe_text(citation.snippet),
            ]
        )
    for column, width in (("A", 36), ("B", 16), ("C", 90)):
        sheet.column_dimensions[column].width = width


def render_xlsx(report: ReportSpec) -> bytes:
    """Render one report to an XLSX byte string."""
    workbook = Workbook()
    _add_summary(workbook, report)
    _add_data(workbook, report)
    _add_chart(workbook, report.chart)
    _add_sql(workbook, report)
    _add_citations(workbook, report)

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
