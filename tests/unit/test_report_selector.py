"""Deterministic chart selection mirrors the UI rules."""

from __future__ import annotations

from app.report.models import ReportColumn
from app.report.selector import MAX_CHART_POINTS, select_chart


def test_single_value_is_stat() -> None:
    chart = select_chart(
        [ReportColumn(name="order_count", type="BIGINT")],
        [[261]],
    )
    assert chart.kind == "stat"
    assert chart.points[0].value == 261
    assert chart.title == "订单数"


def test_single_row_label_and_measure_is_stat() -> None:
    chart = select_chart(
        [
            ReportColumn(name="channel_name", type="VARCHAR"),
            ReportColumn(name="gmv", type="DECIMAL(18,2)"),
        ],
        [["抖音", "120000.50"]],
    )
    assert chart.kind == "stat"
    assert chart.points[0].label == "抖音"
    assert chart.points[0].value == 120000.5


def test_temporal_dimension_is_line_in_query_order() -> None:
    chart = select_chart(
        [
            ReportColumn(name="month", type="VARCHAR"),
            ReportColumn(name="gmv", type="DECIMAL(18,2)"),
        ],
        [["2025-09", "100"], ["2025-10", "120"], ["2025-11", "90"]],
    )
    assert chart.kind == "line"
    assert [point.label for point in chart.points] == ["2025-09", "2025-10", "2025-11"]
    assert [point.value for point in chart.points] == [100.0, 120.0, 90.0]


def test_date_type_is_line_even_without_time_name() -> None:
    chart = select_chart(
        [
            ReportColumn(name="d", type="DATE"),
            ReportColumn(name="gmv", type="DECIMAL(18,2)"),
        ],
        [["2025-11-01", 100], ["2025-11-02", 120]],
    )
    assert chart.kind == "line"


def test_categorical_dimension_is_bar_sorted_desc() -> None:
    chart = select_chart(
        [
            ReportColumn(name="channel_name", type="VARCHAR"),
            ReportColumn(name="gmv", type="DECIMAL(18,2)"),
        ],
        [["天猫", 90], ["抖音", 120], ["京东", 75]],
    )
    assert chart.kind == "bar"
    assert [point.label for point in chart.points] == ["抖音", "天猫", "京东"]
    assert chart.points[0].value == 120.0


def test_bar_is_capped() -> None:
    rows = [[f"渠道{index}", index] for index in range(MAX_CHART_POINTS + 5)]
    chart = select_chart(
        [
            ReportColumn(name="channel_name", type="VARCHAR"),
            ReportColumn(name="gmv", type="BIGINT"),
        ],
        rows,
    )
    assert chart.kind == "bar"
    assert len(chart.points) == MAX_CHART_POINTS


def test_negative_values_keep_table_only() -> None:
    chart = select_chart(
        [
            ReportColumn(name="channel_name", type="VARCHAR"),
            ReportColumn(name="net_gmv", type="DECIMAL(18,2)"),
        ],
        [["抖音", 100], ["天猫", -20]],
    )
    assert chart.kind == "table"
    assert "负值" in chart.reason


def test_missing_numeric_column_keeps_table_only() -> None:
    chart = select_chart(
        [
            ReportColumn(name="channel_name", type="VARCHAR"),
            ReportColumn(name="brand", type="VARCHAR"),
        ],
        [["抖音", "云舟"], ["天猫", "清风"]],
    )
    assert chart.kind == "table"


def test_empty_result_keeps_table_only() -> None:
    chart = select_chart([ReportColumn(name="gmv", type="DECIMAL")], [])
    assert chart.kind == "table"


def test_rate_measure_is_flagged() -> None:
    chart = select_chart(
        [
            ReportColumn(name="channel_name", type="VARCHAR"),
            ReportColumn(name="refund_rate", type="DOUBLE"),
        ],
        [["抖音", 0.03], ["天猫", 0.05]],
    )
    assert chart.kind == "bar"
    assert chart.is_rate is True


def test_numeric_strings_are_parsed() -> None:
    chart = select_chart(
        [
            ReportColumn(name="channel_name", type="VARCHAR"),
            ReportColumn(name="gmv", type="DECIMAL(18,2)"),
        ],
        [["抖音", "1,200.50"], ["天猫", "900.00"]],
    )
    assert chart.kind == "bar"
    assert chart.points[0].value == 1200.5
