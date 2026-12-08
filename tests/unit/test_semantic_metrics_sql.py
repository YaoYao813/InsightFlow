"""Semantic metric expressions execute against the warehouse as defined."""

from __future__ import annotations

from typing import Any

from app.core.config import PROJECT_ROOT
from app.semantic.loader import load_validated_bundle
from app.sql.executor import ReadOnlyExecutor

SEMANTIC_DIR = PROJECT_ROOT / "app" / "semantic"


def _scalar(executor: ReadOnlyExecutor, sql: str) -> list[Any]:
    result = executor.execute(sql)
    assert result.rows, sql
    return result.rows[0]


def test_new_and_old_aov_match_component_metrics(executor: ReadOnlyExecutor) -> None:
    bundle = load_validated_bundle(SEMANTIC_DIR)
    for prefix in ("new", "old"):
        gmv = bundle.metrics[f"{prefix}_user_gmv"].sql_expression
        orders = bundle.metrics[f"{prefix}_user_order_count"].sql_expression
        aov = bundle.metrics[f"{prefix}_user_aov"].sql_expression
        sql = (
            f"SELECT ({gmv}) / NULLIF(({orders}), 0) AS expected, ({aov}) AS actual "
            "FROM fact_order WHERE order_status <> 'cancelled'"
        )
        expected, actual = _scalar(executor, sql)
        assert actual is not None and float(actual) > 0
        assert abs(float(actual) - float(expected)) < 0.01


def test_refund_province_and_region_joins_execute(executor: ReadOnlyExecutor) -> None:
    province_sql = (
        "SELECT fact_order.province AS province, SUM(fact_refund.refund_amount) AS amount "
        "FROM fact_refund JOIN fact_order ON fact_refund.order_id = fact_order.order_id "
        "WHERE fact_refund.refund_status = 'success' "
        "GROUP BY 1 ORDER BY 2 DESC LIMIT 1"
    )
    province, amount = _scalar(executor, province_sql)
    assert province
    assert float(amount) > 0

    region_sql = (
        "SELECT dim_user.region AS region, SUM(fact_refund.refund_amount) AS amount "
        "FROM fact_refund JOIN fact_order ON fact_refund.order_id = fact_order.order_id "
        "JOIN dim_user ON fact_order.user_id = dim_user.user_id "
        "WHERE fact_refund.refund_status = 'success' "
        "GROUP BY 1 ORDER BY 2 DESC LIMIT 1"
    )
    region, region_amount = _scalar(executor, region_sql)
    assert region
    assert float(region_amount) > 0
