"""Deterministic PDF renderer for an executed analysis result."""

from __future__ import annotations

import io
import math
from datetime import date, datetime, timedelta, timezone
from xml.sax.saxutils import escape

from reportlab.graphics.shapes import Circle, Drawing, Line, PolyLine, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.platypus import (
    LongTable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.report.models import ChartPoint, ChartSpec, ReportColumn, ReportSpec
from app.report.selector import (
    display_name,
    is_count_name,
    is_money_name,
    is_rate_name,
    to_number,
)

_FONT = "STSong-Light"
pdfmetrics.registerFont(UnicodeCIDFont(_FONT))

SHANGHAI_TZ = timezone(timedelta(hours=8))
_MAX_PDF_ROWS = 100

_TITLE = ParagraphStyle(
    "ReportTitle",
    fontName=_FONT,
    fontSize=18,
    leading=24,
    textColor=colors.HexColor("#1F4E79"),
    spaceAfter=10,
)
_HEADING = ParagraphStyle(
    "ReportHeading",
    fontName=_FONT,
    fontSize=12,
    leading=16,
    textColor=colors.HexColor("#1F4E79"),
    spaceBefore=10,
    spaceAfter=5,
)
_BODY = ParagraphStyle("ReportBody", fontName=_FONT, fontSize=9.5, leading=14)
_SMALL = ParagraphStyle("ReportSmall", fontName=_FONT, fontSize=7.5, leading=10)
_META = ParagraphStyle("ReportMeta", fontName=_FONT, fontSize=8.5, leading=12)


def _local_time(value: datetime) -> str:
    return value.astimezone(SHANGHAI_TZ).strftime("%Y-%m-%d %H:%M:%S")


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _number_text(value: float, column: ReportColumn) -> str:
    if is_rate_name(column.name):
        return f"{value * 100:,.2f}%"
    if is_money_name(column.name):
        return f"{value:,.2f}"
    if is_count_name(column.name):
        return f"{value:,.0f}"
    if float(value).is_integer():
        return f"{value:,.0f}"
    return f"{value:,.2f}"


def _format_value(value: object, column: ReportColumn) -> str:
    if value is None:
        return ""
    upper = column.type.upper()
    if any(hint in upper for hint in ("INT", "DECIMAL", "NUMERIC", "DOUBLE", "FLOAT", "REAL")):
        number = to_number(value)
        if number is not None:
            return _number_text(number, column)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value)


def _point_value(value: float, is_rate: bool, *, compact: bool = False) -> str:
    if is_rate:
        return f"{value * 100:.2f}%"
    if compact and abs(value) >= 10_000:
        return f"{value / 10_000:,.1f}万"
    if float(value).is_integer():
        return f"{value:,.0f}"
    return f"{value:,.2f}"


def _stat_drawing(chart: ChartSpec, width: float) -> Drawing:
    point = chart.points[0]
    drawing = Drawing(width, 72)
    drawing.add(
        String(0, 46, _point_value(point.value, chart.is_rate), fontName=_FONT, fontSize=26)
    )
    drawing.add(
        String(
            0,
            24,
            _truncate(point.label, 60),
            fontName=_FONT,
            fontSize=9,
            fillColor=colors.HexColor("#57606A"),
        )
    )
    return drawing


def _bar_drawing(chart: ChartSpec, width: float) -> Drawing:
    points = chart.points
    height = max(80.0, 30.0 + len(points) * 22.0)
    drawing = Drawing(width, height)
    longest = max((len(point.label) for point in points), default=4)
    left = min(150.0, max(80.0, longest * 7.0 + 12.0))
    right = 72.0
    plot = max(10.0, width - left - right)
    maximum = max((point.value for point in points), default=0.0) or 1.0
    drawing.add(Line(left, 10, left, height - 10, strokeColor=colors.HexColor("#8C959F")))
    for index, point in enumerate(points):
        y = height - 24 - index * 22
        drawing.add(
            String(
                left - 6,
                y + 4,
                _truncate(point.label, 18),
                fontName=_FONT,
                fontSize=8,
                textAnchor="end",
            )
        )
        bar_width = max(0.0, point.value / maximum * plot)
        drawing.add(
            Rect(
                left,
                y,
                bar_width,
                14,
                fillColor=colors.HexColor("#2F6DAE"),
                strokeColor=colors.HexColor("#2F6DAE"),
                strokeWidth=0,
            )
        )
        drawing.add(
            String(
                left + bar_width + 4,
                y + 4,
                _point_value(point.value, chart.is_rate),
                fontName=_FONT,
                fontSize=7.5,
            )
        )
    return drawing


def _line_drawing(chart: ChartSpec, width: float) -> Drawing:
    points: list[ChartPoint] = chart.points
    height = 210.0
    left, right, top, bottom = 56.0, 20.0, 16.0, 36.0
    plot_width = max(10.0, width - left - right)
    plot_height = height - top - bottom
    maximum = max((point.value for point in points), default=0.0) or 1.0
    drawing = Drawing(width, height)

    for index in range(5):
        value = maximum * index / 4
        y = top + plot_height * index / 4
        drawing.add(Line(left, y, width - right, y, strokeColor=colors.HexColor("#E1E4E8")))
        drawing.add(
            String(
                left - 5,
                y - 2,
                _point_value(value, chart.is_rate, compact=True),
                fontName=_FONT,
                fontSize=7,
                textAnchor="end",
                fillColor=colors.HexColor("#57606A"),
            )
        )

    step = plot_width / (len(points) - 1) if len(points) > 1 else 0.0
    coordinates: list[float] = []
    for index, point in enumerate(points):
        x = left + index * step
        y = top + point.value / maximum * plot_height
        coordinates.extend([x, y])
        drawing.add(
            Circle(
                x,
                y,
                2.2,
                fillColor=colors.HexColor("#2F6DAE"),
                strokeColor=colors.HexColor("#2F6DAE"),
                strokeWidth=0,
            )
        )
    if len(coordinates) >= 4:
        drawing.add(PolyLine(coordinates, strokeColor=colors.HexColor("#2F6DAE"), strokeWidth=1.5))

    label_every = max(1, math.ceil(len(points) / 6))
    for index, point in enumerate(points):
        if index % label_every == 0 or index == len(points) - 1:
            drawing.add(
                String(
                    left + index * step,
                    8,
                    _truncate(point.label, 10),
                    fontName=_FONT,
                    fontSize=6.5,
                    textAnchor="middle",
                )
            )
    return drawing


def _chart_drawing(chart: ChartSpec, width: float) -> Drawing | None:
    if chart.kind == "stat" and chart.points:
        return _stat_drawing(chart, width)
    if chart.kind == "bar" and chart.points:
        return _bar_drawing(chart, width)
    if chart.kind == "line" and len(chart.points) > 1:
        return _line_drawing(chart, width)
    return None


def _data_table(report: ReportSpec, available_width: float) -> LongTable | None:
    if not report.columns or not report.rows:
        return None
    columns = report.columns
    rows = report.rows[:_MAX_PDF_ROWS]
    header = [Paragraph(f"<b>{escape(display_name(c.name))}</b>", _SMALL) for c in columns]
    body = [
        [
            Paragraph(
                escape(_format_value(row[index] if index < len(row) else None, column)),
                _SMALL,
            )
            for index, column in enumerate(columns)
        ]
        for row in rows
    ]
    width = available_width / len(columns)
    table = LongTable([header, *body], colWidths=[width] * len(columns), repeatRows=1)
    numeric_columns = [
        index
        for index, column in enumerate(columns)
        if column.type.upper().startswith(("INT", "DECIMAL", "NUMERIC", "DOUBLE", "FLOAT"))
    ]
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F4E79")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, -1), _FONT),
        ("FONTSIZE", (0, 0), (-1, -1), 7.5),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#D0D7DE")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F6F8FA")]),
        ("LEFTPADDING", (0, 0), (-1, -1), 3),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]
    for index in numeric_columns:
        style.append(("ALIGN", (index, 1), (index, -1), "RIGHT"))
    table.setStyle(TableStyle(style))
    return table


def _footer(canvas, doc) -> None:  # noqa: ANN001
    canvas.saveState()
    canvas.setFont(_FONT, 7)
    canvas.setFillColor(colors.HexColor("#777777"))
    canvas.drawString(16 * mm, 8 * mm, "InsightFlow · 只读经营分析平台 · 确定性渲染")
    canvas.drawRightString(doc.pagesize[0] - 16 * mm, 8 * mm, f"第 {doc.page} 页")
    canvas.restoreState()


def render_pdf(report: ReportSpec) -> bytes:
    """Render one report to a PDF byte string."""
    buffer = io.BytesIO()
    pagesize = landscape(A4) if len(report.columns) > 6 else A4
    document = SimpleDocTemplate(
        buffer,
        pagesize=pagesize,
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
        title="InsightFlow 经营分析报告",
        author="InsightFlow",
    )
    story = [Paragraph("InsightFlow 经营分析报告", _TITLE)]

    meta_rows = [
        ("问题", report.question),
        ("运行 ID", report.run_id),
        ("生成时间", _local_time(report.exported_at)),
        (
            "结果行数",
            f"{report.row_count}{'（已截断）' if report.truncated else ''}",
        ),
        ("图表", f"{report.chart.title}｜{report.chart.reason}"),
    ]
    meta = Table(
        [
            [Paragraph(f"<b>{escape(key)}</b>", _META), Paragraph(escape(value), _META)]
            for key, value in meta_rows
        ],
        colWidths=[24 * mm, document.width - 24 * mm],
    )
    meta.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    story.extend([meta, Spacer(1, 4)])

    story.append(Paragraph("结论", _HEADING))
    story.append(Paragraph(escape(report.answer or "—"), _BODY))

    drawing = _chart_drawing(report.chart, document.width)
    if drawing is not None:
        story.extend([Paragraph("图表", _HEADING), drawing])

    table = _data_table(report, document.width)
    if table is not None:
        story.append(Paragraph("数据明细", _HEADING))
        story.append(table)
        if len(report.rows) > _MAX_PDF_ROWS:
            story.append(
                Paragraph(
                    f"仅展示前 {_MAX_PDF_ROWS} 行；完整数据请导出 Excel。",
                    _SMALL,
                )
            )

    if report.citations:
        story.append(Paragraph("依据", _HEADING))
        for citation in report.citations[:8]:
            title = escape(citation.title or citation.source_type or "依据")
            story.append(Paragraph(f"· <b>{title}</b>：{escape(citation.snippet)}", _SMALL))

    if report.sql:
        story.extend([Paragraph("SQL", _HEADING), Paragraph(escape(report.sql), _SMALL)])

    document.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buffer.getvalue()
