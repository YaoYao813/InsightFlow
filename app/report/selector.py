"""Deterministic chart selection from result columns and rows.

This mirrors the UI rules in ``app/static/app.js`` so exports and the browser
make the same decision: single value -> stat, time dimension -> line,
categorical dimension -> sorted bar, signed/ambiguous results -> table only.
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.report.models import ChartPoint, ChartSpec, ReportColumn

MAX_CHART_POINTS = 20

_TIME_PATTERN = re.compile(
    r"日期|时间|date|time|month|月份|季度|quarter|year|年份|week|周|day|天",
    re.IGNORECASE,
)
_RATE_PATTERN = re.compile(r"rate|ratio|percent|率|占比|比例|转化率", re.IGNORECASE)
_MONEY_PATTERN = re.compile(
    r"gmv|amount|aov|price|revenue|cost|金额|客单价|收入|成本|优惠", re.IGNORECASE
)
_COUNT_PATTERN = re.compile(r"count|quantity|qty|数|件数|人数", re.IGNORECASE)

_NUMERIC_TYPE_HINTS = (
    "INT",
    "DECIMAL",
    "NUMERIC",
    "DOUBLE",
    "FLOAT",
    "REAL",
    "HUGEINT",
    "UBIGINT",
)
_TEMPORAL_TYPE_HINTS = ("DATE", "TIMESTAMP", "DATETIME", "TIME")

DISPLAY_NAMES: dict[str, str] = {
    "channel_name": "渠道",
    "channel_type": "渠道类型",
    "category_name": "品类",
    "brand": "品牌",
    "product_name": "商品",
    "province": "省份",
    "region": "区域",
    "user_level": "用户等级",
    "month": "月份",
    "quarter": "季度",
    "week": "周",
    "day": "日期",
    "order_date_key": "日期",
    "gmv": "GMV",
    "order_count": "订单数",
    "refund_amount": "退款金额",
    "refund_order_count": "退款订单数",
    "refund_rate": "退款率",
    "refund_reason": "退款原因",
    "aov": "客单价",
    "new_user_gmv": "新客 GMV",
    "old_user_gmv": "老客 GMV",
    "new_user_order_count": "新客订单数",
    "old_user_order_count": "老客订单数",
    "new_user_aov": "新客客单价",
    "old_user_aov": "老客客单价",
    "paid_user_count": "支付用户数",
    "new_user_count": "新用户数",
    "repurchase_rate": "复购率",
    "discount_amount": "优惠金额",
    "item_quantity": "商品件数",
    "order_status": "订单状态",
    "new_user": "新客",
}


def display_name(name: str) -> str:
    """Return the Chinese label used in reports, falling back to the raw name."""
    return DISPLAY_NAMES.get(name.lower(), name)


def is_rate_name(name: str) -> bool:
    return bool(_RATE_PATTERN.search(name))


def is_money_name(name: str) -> bool:
    return bool(_MONEY_PATTERN.search(name))


def is_count_name(name: str) -> bool:
    return bool(_COUNT_PATTERN.search(name))


def is_temporal_column(column: ReportColumn) -> bool:
    upper = column.type.upper()
    return any(upper.startswith(hint) for hint in _TEMPORAL_TYPE_HINTS) or bool(
        _TIME_PATTERN.search(column.name)
    )


def to_number(value: Any) -> float | None:
    """Convert warehouse values to a finite float for charting only."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        number = float(value)
    elif isinstance(value, str):
        text = value.strip().replace(",", "").replace("￥", "").replace("¥", "")
        if text.endswith("%"):
            text = text[:-1]
        if text.startswith("(") and text.endswith(")"):
            text = f"-{text[1:-1]}"
        try:
            number = float(text)
        except ValueError:
            return None
    else:
        return None
    return number if math.isfinite(number) else None


def _cell(row: list[Any], index: int) -> Any:
    return row[index] if index < len(row) else None


def _column_is_numeric(column: ReportColumn, rows: list[list[Any]], index: int) -> bool:
    if any(hint in column.type.upper() for hint in _NUMERIC_TYPE_HINTS):
        return True
    values = [value for value in (_cell(row, index) for row in rows) if value is not None]
    if not values:
        return False
    return all(to_number(value) is not None for value in values)


def _label(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value)


def _stat(
    *,
    title: str,
    reason: str,
    x_name: str | None,
    y_name: str,
    value: float,
    label: str,
    is_rate: bool,
) -> ChartSpec:
    return ChartSpec(
        kind="stat",
        title=title,
        reason=reason,
        x_name=x_name,
        y_name=y_name,
        is_rate=is_rate,
        points=[ChartPoint(label=label, value=value)],
    )


def select_chart(columns: list[ReportColumn], rows: list[list[Any]]) -> ChartSpec:
    """Choose a deterministic chart; never calls an LLM."""
    if not columns or not rows:
        return ChartSpec(kind="table", title="查询结果", reason="查询结果为空，仅展示表格")

    if len(columns) == 1:
        column = columns[0]
        name = display_name(column.name)
        value = to_number(_cell(rows[0], 0)) if len(rows) == 1 else None
        if value is not None:
            return _stat(
                title=name,
                reason="单行单值指标",
                x_name=None,
                y_name=name,
                value=value,
                label=name,
                is_rate=is_rate_name(column.name),
            )
        return ChartSpec(
            kind="table",
            title=name,
            reason="单列多行或非数值结果，仅展示表格",
        )

    measure_index = next(
        (
            index
            for index in range(1, len(columns))
            if _column_is_numeric(columns[index], rows, index)
        ),
        None,
    )
    if measure_index is None:
        return ChartSpec(
            kind="table",
            title="查询结果",
            reason="没有可绘制的数值列，仅展示表格",
        )

    values = [to_number(_cell(row, measure_index)) for row in rows]
    if any(value is None for value in values):
        return ChartSpec(
            kind="table",
            title="查询结果",
            reason="数值列包含空值或非数值，仅展示表格",
        )

    label_column = columns[0]
    measure_column = columns[measure_index]
    label_name = display_name(label_column.name)
    measure_name = display_name(measure_column.name)
    rate = is_rate_name(measure_column.name)
    points = [
        ChartPoint(label=_label(_cell(row, 0)), value=float(value))
        for row, value in zip(rows, values, strict=True)
        if value is not None
    ]

    if len(rows) == 1:
        point = points[0]
        return _stat(
            title=measure_name,
            reason=f"单行结果，展示{label_name}={point.label}",
            x_name=label_name,
            y_name=measure_name,
            value=point.value,
            label=point.label,
            is_rate=rate,
        )

    if any(point.value < 0 for point in points):
        return ChartSpec(
            kind="table",
            title=f"{measure_name} · 按{label_name}",
            reason="包含负值的有符号指标需要发散图，当前仅展示表格",
        )

    if is_temporal_column(label_column):
        return ChartSpec(
            kind="line",
            title=f"{measure_name} · 按{label_name}",
            reason="时间维度，按查询顺序绘制折线",
            x_name=label_name,
            y_name=measure_name,
            is_rate=rate,
            points=points[:MAX_CHART_POINTS],
        )

    ordered = sorted(points, key=lambda point: point.value, reverse=True)[:MAX_CHART_POINTS]
    return ChartSpec(
        kind="bar",
        title=f"{measure_name} · 按{label_name}",
        reason="类目维度，按数值降序绘制条形图",
        x_name=label_name,
        y_name=measure_name,
        is_rate=rate,
        points=ordered,
    )
