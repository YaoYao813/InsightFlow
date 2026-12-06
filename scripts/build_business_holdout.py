"""Build the frozen business holdout suite.

This suite is intentionally separate from the 24 tuning cases. Do not use its
failures to tune prompts/templates; use it only as a generalization check.

Usage:
    python scripts/build_business_holdout.py
    python -m app.evals.business --suite business_holdout
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUITE_PATH = ROOT / "app" / "evals" / "suites" / "business_holdout.json"

NOT_CANCELLED = "order_status <> 'cancelled'"
SUCCESS_REFUND = "refund_status = 'success'"


def turn(user: str, behavior: str = "answer") -> dict:
    return {"user": user, "expected_behavior": behavior}


def fact(key: str, sql: str, description: str = "", terms: list[str] | None = None) -> dict:
    return {
        "key": key,
        "description": description,
        "sql": sql,
        "must_include": terms or [],
        "required": True,
    }


def case(
    key: str,
    title: str,
    category: str,
    turns: list[dict],
    facts: list[dict] | None = None,
    *,
    dimensions: list[str] | None = None,
    min_queries: int = 1,
    tags: list[str] | None = None,
) -> dict:
    return {
        "case_key": key,
        "title": title,
        "category": category,
        "difficulty": "hard",
        "tags": tags or [],
        "turns": turns,
        "required_facts": facts or [],
        "required_dimensions": dimensions or [],
        "min_queries": min_queries,
    }


def order_filter(alias: str = "") -> str:
    prefix = f"{alias}." if alias else ""
    return f"{prefix}{NOT_CANCELLED}"


def refund_filter(alias: str = "") -> str:
    prefix = f"{alias}." if alias else ""
    return f"{prefix}{SUCCESS_REFUND}"


def refund_time_2025(alias: str = "") -> str:
    prefix = f"{alias}." if alias else ""
    return (
        f"{prefix}refund_time >= TIMESTAMP '2025-01-01 00:00:00' "
        f"AND {prefix}refund_time < TIMESTAMP '2026-01-01 00:00:00'"
    )


def month_range(alias: str, month: int) -> str:
    prefix = f"{alias}." if alias else ""
    return (
        f"{prefix}order_date_key BETWEEN DATE '2025-{month:02d}-01' "
        f"AND DATE '2025-{month:02d}-{_last_day(month)}'"
    )


def refund_month_range(alias: str, month: int) -> str:
    prefix = f"{alias}." if alias else ""
    return (
        f"{prefix}refund_time >= TIMESTAMP '2025-{month:02d}-01 00:00:00' "
        f"AND {prefix}refund_time < TIMESTAMP '2025-{month + 1:02d}-01 00:00:00'"
        if month < 12
        else f"{prefix}refund_time >= TIMESTAMP '2025-12-01 00:00:00' "
        f"AND {prefix}refund_time < TIMESTAMP '2026-01-01 00:00:00'"
    )


def _last_day(month: int) -> int:
    return {
        1: 31,
        2: 28,
        3: 31,
        4: 30,
        5: 31,
        6: 30,
        7: 31,
        8: 31,
        9: 30,
        10: 31,
        11: 30,
        12: 31,
    }[month]


CASES = [
    # Multi-turn
    case(
        "H-MT-01",
        "八月品类 GMV 追问退款",
        "multi_turn",
        [turn("2025 年 8 月各品类 GMV 是多少？"), turn("退款金额呢？")],
        [
            fact(
                "aug_top_category",
                "SELECT p.category_name, SUM(o.pay_amount) AS v "
                "FROM fact_order o JOIN fact_order_item i ON o.order_id = i.order_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {order_filter('o')} AND {month_range('o', 8)} "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
            fact(
                "aug_top_category_refund",
                "SELECT p.category_name, SUM(r.refund_amount) AS v "
                "FROM fact_refund r JOIN fact_order_item i ON r.order_item_id = i.order_item_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {refund_filter('r')} AND {refund_month_range('r', 8)} "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["category_name"],
        min_queries=2,
    ),
    case(
        "H-MT-02",
        "九月 GMV 下降追问渠道",
        "multi_turn",
        [
            turn("2025 年 9 月 GMV 比 8 月下降了多少百分比？"),
            turn("按渠道拆一下，哪个渠道下降最多，为什么？"),
        ],
        [
            fact(
                "sep_aug_growth",
                "SELECT (s.gmv - a.gmv) / NULLIF(a.gmv, 0) "
                "FROM (SELECT SUM(pay_amount) AS gmv FROM fact_order "
                f"WHERE {order_filter()} AND {month_range('', 9)}) s CROSS JOIN "
                "(SELECT SUM(pay_amount) AS gmv FROM fact_order "
                f"WHERE {order_filter()} AND {month_range('', 8)}) a",
            ),
            fact(
                "natural_sep_aug_change",
                "WITH m AS (SELECT c.channel_name, "
                "SUM(CASE WHEN month(o.order_date_key) = 8 THEN o.pay_amount ELSE 0 END) AS aug, "
                "SUM(CASE WHEN month(o.order_date_key) = 9 THEN o.pay_amount ELSE 0 END) AS sep "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND {month_range('o', 8)} "
                "OR " + f"{order_filter('o')} AND {month_range('o', 9)} "
                "GROUP BY 1) SELECT channel_name, sep - aug AS v FROM m "
                "ORDER BY 2 ASC LIMIT 1",
                terms=["自然流量"],
            ),
            fact(
                "natural_orders_aug_sep",
                "SELECT SUM(CASE WHEN month(order_date_key) = 8 THEN 1 ELSE 0 END) AS aug_orders, "
                "SUM(CASE WHEN month(order_date_key) = 9 THEN 1 ELSE 0 END) AS sep_orders "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND c.channel_name = '自然流量' "
                "AND o.order_date_key BETWEEN DATE '2025-08-01' AND DATE '2025-09-30'",
                terms=["自然流量"],
            ),
        ],
        dimensions=["channel_name"],
        min_queries=2,
        tags=["context"],
    ),
    case(
        "H-MT-03",
        "二季度订单追问客单价",
        "multi_turn",
        [turn("2025 年第二季度各渠道订单数是多少？"), turn("客单价也一起看。")],
        [
            fact(
                "q2_top_order_channel",
                "SELECT c.channel_name, COUNT(DISTINCT o.order_id) AS v "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND o.order_date_key BETWEEN DATE '2025-04-01' "
                "AND DATE '2025-06-30' GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
            fact(
                "q2_top_aov_channel",
                "SELECT c.channel_name, "
                "SUM(o.pay_amount) / NULLIF(COUNT(DISTINCT o.order_id), 0) AS v "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND o.order_date_key BETWEEN DATE '2025-04-01' "
                "AND DATE '2025-06-30' GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["channel_name"],
        min_queries=2,
        tags=["context"],
    ),
    case(
        "H-MT-04",
        "九月退款率追问原因",
        "multi_turn",
        [turn("2025 年 9 月退款率是多少？"), turn("按退款原因拆一下。")],
        [
            fact(
                "sep_refund_rate",
                "WITH r AS (SELECT SUM(refund_amount) AS amt FROM fact_refund "
                f"WHERE {refund_filter()} AND {refund_month_range('', 9)}), "
                "g AS (SELECT SUM(pay_amount) AS gmv FROM fact_order "
                f"WHERE {order_filter()} AND {month_range('', 9)}) "
                "SELECT r.amt / NULLIF(g.gmv, 0) FROM r CROSS JOIN g",
            ),
            fact(
                "sep_top_reason_rate",
                "WITH r AS (SELECT refund_reason, SUM(refund_amount) AS amt "
                "FROM fact_refund "
                f"WHERE {refund_filter()} AND {refund_month_range('', 9)} GROUP BY 1), "
                "g AS (SELECT SUM(pay_amount) AS gmv FROM fact_order "
                f"WHERE {order_filter()} AND {month_range('', 9)}) "
                "SELECT r.refund_reason, r.amt / NULLIF(g.gmv, 0) "
                "FROM r CROSS JOIN g ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["refund_reason"],
        min_queries=2,
        tags=["context"],
    ),
    # Attribution
    case(
        "H-AT-01",
        "八月到九月渠道下降归因",
        "attribution",
        [turn("对比 2025 年 8 月和 9 月，哪个渠道 GMV 下降最多？为什么？")],
        [
            fact(
                "top_declining_channel",
                "WITH m AS (SELECT c.channel_name, "
                "SUM(CASE WHEN month(o.order_date_key) = 8 THEN o.pay_amount ELSE 0 END) AS aug, "
                "SUM(CASE WHEN month(o.order_date_key) = 9 THEN o.pay_amount ELSE 0 END) AS sep "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND o.order_date_key BETWEEN DATE '2025-08-01' "
                "AND DATE '2025-09-30' GROUP BY 1) "
                "SELECT channel_name, sep - aug AS v FROM m ORDER BY 2 ASC LIMIT 1",
                terms=["自然流量"],
            ),
            fact(
                "natural_aug_sep_gmv",
                "SELECT SUM(CASE WHEN month(order_date_key) = 8 THEN pay_amount ELSE 0 END), "
                "SUM(CASE WHEN month(order_date_key) = 9 THEN pay_amount ELSE 0 END) "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND c.channel_name = '自然流量' "
                "AND o.order_date_key BETWEEN DATE '2025-08-01' AND DATE '2025-09-30'",
                terms=["自然流量"],
            ),
            fact(
                "natural_aug_sep_orders",
                "SELECT SUM(CASE WHEN month(order_date_key) = 8 THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN month(order_date_key) = 9 THEN 1 ELSE 0 END) "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND c.channel_name = '自然流量' "
                "AND o.order_date_key BETWEEN DATE '2025-08-01' AND DATE '2025-09-30'",
                terms=["自然流量"],
            ),
        ],
        dimensions=["channel_name"],
        min_queries=1,
    ),
    case(
        "H-AT-02",
        "九月退款率上升归因",
        "attribution",
        [turn("2025 年 9 月退款率为什么上升？拆到渠道和退款原因。")],
        [
            fact(
                "aug_sep_refund_rate",
                "WITH r AS (SELECT month(refund_time) AS m, SUM(refund_amount) AS amt "
                "FROM fact_refund "
                f"WHERE {refund_filter()} AND refund_time >= TIMESTAMP '2025-08-01 00:00:00' "
                "AND refund_time < TIMESTAMP '2025-10-01 00:00:00' GROUP BY 1), "
                "g AS (SELECT month(order_date_key) AS m, SUM(pay_amount) AS gmv "
                "FROM fact_order "
                f"WHERE {order_filter()} AND order_date_key BETWEEN DATE '2025-08-01' "
                "AND DATE '2025-09-30' GROUP BY 1) "
                "SELECT r.m, r.amt / g.gmv FROM r JOIN g USING (m) ORDER BY 1",
            ),
            fact(
                "sep_top_refund_channel_rate",
                "WITH r AS (SELECT c.channel_name, SUM(r.refund_amount) AS amt "
                "FROM fact_refund r JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {refund_filter('r')} AND {refund_month_range('r', 9)} GROUP BY 1), "
                "g AS (SELECT c.channel_name, SUM(o.pay_amount) AS gmv "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND {month_range('o', 9)} GROUP BY 1) "
                "SELECT r.channel_name, r.amt / NULLIF(g.gmv, 0) "
                "FROM r JOIN g USING (channel_name) "
                "ORDER BY 2 DESC LIMIT 1",
                terms=["私域社群"],
            ),
            fact(
                "sep_top_reason",
                "SELECT refund_reason, SUM(refund_amount) AS v FROM fact_refund "
                f"WHERE {refund_filter()} AND {refund_month_range('', 9)} "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["channel_name", "refund_reason"],
        min_queries=1,
    ),
    case(
        "H-AT-03",
        "三季度新客 GMV 来源",
        "attribution",
        [turn("2025 年第三季度新客 GMV 主要来自哪个渠道？")],
        [
            fact(
                "q3_new_gmv",
                "SELECT SUM(CASE WHEN is_new_user THEN pay_amount ELSE 0 END) "
                "FROM fact_order "
                f"WHERE {order_filter()} AND order_date_key BETWEEN DATE '2025-07-01' "
                "AND DATE '2025-09-30'",
            ),
            fact(
                "q3_new_top_channel",
                "SELECT c.channel_name, "
                "SUM(CASE WHEN o.is_new_user THEN o.pay_amount ELSE 0 END) AS v "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND o.order_date_key BETWEEN DATE '2025-07-01' "
                "AND DATE '2025-09-30' GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["channel_name"],
        min_queries=1,
    ),
    case(
        "H-AT-04",
        "品牌退款归因",
        "attribution",
        [turn("2025 年退款金额最高的品牌是什么？主要退款原因是什么？")],
        [
            fact(
                "top_refund_brand",
                "SELECT p.brand, SUM(r.refund_amount) AS v FROM fact_refund r "
                "JOIN fact_order_item i ON r.order_item_id = i.order_item_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {refund_filter('r')} AND {refund_time_2025('r')} "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
            fact(
                "yunzhou_top_reason",
                "SELECT r.refund_reason, SUM(r.refund_amount) AS v FROM fact_refund r "
                "JOIN fact_order_item i ON r.order_item_id = i.order_item_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {refund_filter('r')} AND p.brand = '云舟' "
                f"AND {refund_time_2025('r')} GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["brand", "refund_reason"],
        min_queries=1,
    ),
    # Trade-off
    case(
        "H-TR-01",
        "九月 GMV 与退款权衡",
        "tradeoff",
        [turn("2025 年 9 月 GMV 下降但退款率上升，哪个影响更大？")],
        [
            fact(
                "sep_gmv",
                "SELECT SUM(pay_amount) FROM fact_order "
                f"WHERE {order_filter()} AND {month_range('', 9)}",
            ),
            fact(
                "sep_refund",
                "SELECT SUM(refund_amount) FROM fact_refund "
                f"WHERE {refund_filter()} AND {refund_month_range('', 9)}",
            ),
            fact(
                "sep_net_gmv",
                "SELECT (SELECT SUM(pay_amount) FROM fact_order "
                f"WHERE {order_filter()} AND {month_range('', 9)}) - "
                "(SELECT SUM(refund_amount) FROM fact_refund "
                f"WHERE {refund_filter()} AND {refund_month_range('', 9)})",
            ),
        ],
        min_queries=1,
    ),
    case(
        "H-TR-02",
        "私域社群九月退款率",
        "tradeoff",
        [turn("2025 年 9 月私域社群退款率很高，值得继续投吗？")],
        [
            fact(
                "private_sep_gmv",
                "SELECT SUM(o.pay_amount) FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND c.channel_name = '私域社群' "
                f"AND {month_range('o', 9)}",
            ),
            fact(
                "private_sep_refund_rate",
                "WITH r AS (SELECT SUM(r.refund_amount) AS amt FROM fact_refund r "
                "JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {refund_filter('r')} AND c.channel_name = '私域社群' "
                f"AND {refund_month_range('r', 9)}), "
                "g AS (SELECT SUM(o.pay_amount) AS gmv FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND c.channel_name = '私域社群' "
                f"AND {month_range('o', 9)}) SELECT r.amt / NULLIF(g.gmv, 0) FROM r CROSS JOIN g",
            ),
        ],
        dimensions=["channel_name"],
        min_queries=1,
    ),
    case(
        "H-TR-03",
        "渠道质量对比",
        "tradeoff",
        [turn("信息流广告和活动会场，哪个渠道质量更好？")],
        [
            fact(
                "info_2025_refund_rate",
                "WITH r AS (SELECT SUM(r.refund_amount) AS amt FROM fact_refund r "
                "JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {refund_filter('r')} AND c.channel_name = '信息流广告' "
                f"AND {refund_time_2025('r')}), "
                "g AS (SELECT SUM(o.pay_amount) AS gmv FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND c.channel_name = '信息流广告' "
                "AND o.order_date_key BETWEEN DATE '2025-01-01' AND DATE '2025-12-31') "
                "SELECT r.amt / NULLIF(g.gmv, 0) FROM r CROSS JOIN g",
            ),
            fact(
                "activity_2025_refund_rate",
                "WITH r AS (SELECT SUM(r.refund_amount) AS amt FROM fact_refund r "
                "JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {refund_filter('r')} AND c.channel_name = '活动会场' "
                f"AND {refund_time_2025('r')}), "
                "g AS (SELECT SUM(o.pay_amount) AS gmv FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND c.channel_name = '活动会场' "
                "AND o.order_date_key BETWEEN DATE '2025-01-01' AND DATE '2025-12-31') "
                "SELECT r.amt / NULLIF(g.gmv, 0) FROM r CROSS JOIN g",
            ),
        ],
        dimensions=["channel_name"],
        min_queries=1,
    ),
    case(
        "H-TR-04",
        "老客结构质量",
        "tradeoff",
        [turn("2025 年第三季度老客 GMV 下降但订单数上升，增长质量怎么样？")],
        [
            fact(
                "old_q2_q3_gmv",
                "SELECT SUM(CASE WHEN quarter(order_date_key) = 2 "
                "AND NOT is_new_user THEN pay_amount ELSE 0 END), "
                "SUM(CASE WHEN quarter(order_date_key) = 3 "
                "AND NOT is_new_user THEN pay_amount ELSE 0 END) "
                "FROM fact_order "
                f"WHERE {order_filter()} AND order_date_key BETWEEN DATE '2025-04-01' "
                "AND DATE '2025-09-30'",
            ),
            fact(
                "old_q2_q3_orders",
                "SELECT COUNT(DISTINCT CASE WHEN quarter(order_date_key) = 2 "
                "AND NOT is_new_user THEN order_id END), "
                "COUNT(DISTINCT CASE WHEN quarter(order_date_key) = 3 "
                "AND NOT is_new_user THEN order_id END) "
                "FROM fact_order "
                f"WHERE {order_filter()} AND order_date_key BETWEEN DATE '2025-04-01' "
                "AND DATE '2025-09-30'",
            ),
        ],
        min_queries=1,
    ),
    # Additional holdout wave
    case(
        "H-MT-05",
        "三月渠道追问退款率",
        "multi_turn",
        [turn("2025 年 3 月各渠道 GMV 是多少？"), turn("退款率也一起看。")],
        [
            fact(
                "mar_top_channel_gmv",
                "SELECT c.channel_name, SUM(o.pay_amount) AS v "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND {month_range('o', 3)} "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
            fact(
                "mar_top_channel_refund_rate",
                "WITH r AS (SELECT c.channel_name, SUM(r.refund_amount) AS amt "
                "FROM fact_refund r JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {refund_filter('r')} AND {refund_month_range('r', 3)} GROUP BY 1), "
                "g AS (SELECT c.channel_name, SUM(o.pay_amount) AS gmv "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND {month_range('o', 3)} GROUP BY 1) "
                "SELECT r.channel_name, r.amt / NULLIF(g.gmv, 0) "
                "FROM r JOIN g USING (channel_name) ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["channel_name"],
        min_queries=2,
        tags=["context"],
    ),
    case(
        "H-MT-06",
        "一季度到二季度增长追问品类",
        "multi_turn",
        [
            turn("2025 年第二季度 GMV 比第一季度增长多少？"),
            turn("按品类拆一下，为什么？"),
        ],
        [
            fact(
                "q1_q2_growth",
                "SELECT (q2.gmv - q1.gmv) / NULLIF(q1.gmv, 0) "
                "FROM (SELECT SUM(pay_amount) AS gmv FROM fact_order "
                f"WHERE {order_filter()} AND order_date_key BETWEEN DATE '2025-04-01' "
                "AND DATE '2025-06-30') q2 CROSS JOIN "
                "(SELECT SUM(pay_amount) AS gmv FROM fact_order "
                f"WHERE {order_filter()} AND order_date_key BETWEEN DATE '2025-01-01' "
                "AND DATE '2025-03-31') q1",
            ),
            fact(
                "q1_q2_top_category_growth",
                "WITH m AS (SELECT p.category_name, "
                "SUM(CASE WHEN quarter(o.order_date_key) = 1 THEN o.pay_amount ELSE 0 END) AS q1, "
                "SUM(CASE WHEN quarter(o.order_date_key) = 2 THEN o.pay_amount ELSE 0 END) AS q2 "
                "FROM fact_order o JOIN fact_order_item i ON o.order_id = i.order_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {order_filter('o')} AND o.order_date_key BETWEEN DATE '2025-01-01' "
                "AND DATE '2025-06-30' GROUP BY 1) "
                "SELECT category_name, q2 - q1 AS v FROM m ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["category_name"],
        min_queries=2,
        tags=["context"],
    ),
    case(
        "H-MT-07",
        "五月退款品类追问原因",
        "multi_turn",
        [turn("2025 年 5 月退款金额最高的品类是什么？"), turn("它的退款原因呢？")],
        [
            fact(
                "may_top_refund_category",
                "SELECT p.category_name, SUM(r.refund_amount) AS v "
                "FROM fact_refund r JOIN fact_order_item i ON r.order_item_id = i.order_item_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {refund_filter('r')} AND {refund_month_range('r', 5)} "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
            fact(
                "may_food_top_reason",
                "SELECT r.refund_reason, SUM(r.refund_amount) AS v "
                "FROM fact_refund r JOIN fact_order_item i ON r.order_item_id = i.order_item_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {refund_filter('r')} AND p.category_name = '食品' "
                f"AND {refund_month_range('r', 5)} GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["category_name", "refund_reason"],
        min_queries=2,
        tags=["context"],
    ),
    case(
        "H-AT-05",
        "三月到四月品类退款增加",
        "attribution",
        [turn("对比 2025 年 3 月和 4 月，哪个品类退款金额增加最多？为什么？")],
        [
            fact(
                "mar_apr_top_category_refund_increase",
                "WITH m AS (SELECT p.category_name, "
                "SUM(CASE WHEN month(r.refund_time) = 3 THEN r.refund_amount ELSE 0 END) AS mar, "
                "SUM(CASE WHEN month(r.refund_time) = 4 THEN r.refund_amount ELSE 0 END) AS apr "
                "FROM fact_refund r JOIN fact_order_item i ON r.order_item_id = i.order_item_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {refund_filter('r')} AND r.refund_time >= TIMESTAMP '2025-03-01 00:00:00' "
                "AND r.refund_time < TIMESTAMP '2025-05-01 00:00:00' GROUP BY 1) "
                "SELECT category_name, apr - mar AS v FROM m ORDER BY 2 DESC LIMIT 1",
            ),
            fact(
                "home_mar_apr_refund",
                "SELECT SUM(CASE WHEN month(r.refund_time) = 3 THEN r.refund_amount ELSE 0 END), "
                "SUM(CASE WHEN month(r.refund_time) = 4 THEN r.refund_amount ELSE 0 END) "
                "FROM fact_refund r JOIN fact_order_item i ON r.order_item_id = i.order_item_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {refund_filter('r')} AND p.category_name = '家居' "
                "AND r.refund_time >= TIMESTAMP '2025-03-01 00:00:00' "
                "AND r.refund_time < TIMESTAMP '2025-05-01 00:00:00'",
                terms=["家居"],
            ),
        ],
        dimensions=["category_name"],
        min_queries=1,
    ),
    case(
        "H-AT-06",
        "二季度退款率上升归因",
        "attribution",
        [turn("2025 年第二季度退款率为什么上升？拆到渠道和退款原因。")],
        [
            fact(
                "q1_q2_refund_rate",
                "WITH r AS (SELECT quarter(refund_time) AS q, SUM(refund_amount) AS amt "
                "FROM fact_refund "
                f"WHERE {refund_filter()} AND refund_time >= TIMESTAMP '2025-01-01 00:00:00' "
                "AND refund_time < TIMESTAMP '2025-07-01 00:00:00' GROUP BY 1), "
                "g AS (SELECT quarter(order_date_key) AS q, SUM(pay_amount) AS gmv "
                "FROM fact_order "
                f"WHERE {order_filter()} AND order_date_key BETWEEN DATE '2025-01-01' "
                "AND DATE '2025-06-30' GROUP BY 1) "
                "SELECT r.q, r.amt / g.gmv FROM r JOIN g USING (q) ORDER BY 1",
            ),
            fact(
                "q2_top_channel_refund_rate",
                "WITH r AS (SELECT c.channel_name, SUM(r.refund_amount) AS amt "
                "FROM fact_refund r JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {refund_filter('r')} AND r.refund_time >= TIMESTAMP '2025-04-01 00:00:00' "
                "AND r.refund_time < TIMESTAMP '2025-07-01 00:00:00' GROUP BY 1), "
                "g AS (SELECT c.channel_name, SUM(o.pay_amount) AS gmv "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND o.order_date_key BETWEEN DATE '2025-04-01' "
                "AND DATE '2025-06-30' GROUP BY 1) "
                "SELECT r.channel_name, r.amt / NULLIF(g.gmv, 0) "
                "FROM r JOIN g USING (channel_name) ORDER BY 2 DESC LIMIT 1",
                terms=["活动会场"],
            ),
            fact(
                "q2_top_reason",
                "SELECT refund_reason, SUM(refund_amount) AS v FROM fact_refund "
                f"WHERE {refund_filter()} AND refund_time >= TIMESTAMP '2025-04-01 00:00:00' "
                "AND refund_time < TIMESTAMP '2025-07-01 00:00:00' "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["channel_name", "refund_reason"],
        min_queries=1,
    ),
    case(
        "H-AT-07",
        "用户等级退款归因",
        "attribution",
        [turn("2025 年退款金额最高的用户等级是什么？主要退款原因是什么？")],
        [
            fact(
                "top_refund_user_level",
                "SELECT u.user_level, SUM(r.refund_amount) AS v FROM fact_refund r "
                "JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_user u ON o.user_id = u.user_id "
                f"WHERE {refund_filter('r')} AND {refund_time_2025('r')} "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
            fact(
                "normal_level_top_reason",
                "SELECT r.refund_reason, SUM(r.refund_amount) AS v FROM fact_refund r "
                "JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_user u ON o.user_id = u.user_id "
                f"WHERE {refund_filter('r')} AND u.user_level = '普通' "
                f"AND {refund_time_2025('r')} GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["user_level", "refund_reason"],
        min_queries=1,
    ),
    case(
        "H-AT-08",
        "一季度新客品牌来源",
        "attribution",
        [turn("2025 年第一季度新客 GMV 主要来自哪个品牌？")],
        [
            fact(
                "q1_new_gmv",
                "SELECT SUM(CASE WHEN is_new_user THEN pay_amount ELSE 0 END) "
                "FROM fact_order "
                f"WHERE {order_filter()} AND order_date_key BETWEEN DATE '2025-01-01' "
                "AND DATE '2025-03-31'",
            ),
            fact(
                "q1_new_top_brand",
                "SELECT p.brand, SUM(CASE WHEN o.is_new_user THEN o.pay_amount ELSE 0 END) AS v "
                "FROM fact_order o JOIN fact_order_item i ON o.order_id = i.order_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {order_filter('o')} AND o.order_date_key BETWEEN DATE '2025-01-01' "
                "AND DATE '2025-03-31' GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["brand"],
        min_queries=1,
    ),
    case(
        "H-TR-05",
        "四月 GMV 与退款权衡",
        "tradeoff",
        [turn("2025 年 4 月 GMV 下降但退款率上升，哪个影响更大？")],
        [
            fact(
                "apr_gmv",
                "SELECT SUM(pay_amount) FROM fact_order "
                f"WHERE {order_filter()} AND {month_range('', 4)}",
            ),
            fact(
                "apr_refund",
                "SELECT SUM(refund_amount) FROM fact_refund "
                f"WHERE {refund_filter()} AND {refund_month_range('', 4)}",
            ),
            fact(
                "apr_net_gmv",
                "SELECT (SELECT SUM(pay_amount) FROM fact_order "
                f"WHERE {order_filter()} AND {month_range('', 4)}) - "
                "(SELECT SUM(refund_amount) FROM fact_refund "
                f"WHERE {refund_filter()} AND {refund_month_range('', 4)})",
            ),
        ],
        min_queries=1,
    ),
    case(
        "H-TR-06",
        "三月活动会场退款率",
        "tradeoff",
        [turn("2025 年 3 月活动会场退款率很高，值得继续投吗？")],
        [
            fact(
                "activity_mar_gmv",
                "SELECT SUM(o.pay_amount) FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND c.channel_name = '活动会场' "
                f"AND {month_range('o', 3)}",
            ),
            fact(
                "activity_mar_refund_rate",
                "WITH r AS (SELECT SUM(r.refund_amount) AS amt FROM fact_refund r "
                "JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {refund_filter('r')} AND c.channel_name = '活动会场' "
                f"AND {refund_month_range('r', 3)}), "
                "g AS (SELECT SUM(o.pay_amount) AS gmv FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND c.channel_name = '活动会场' "
                f"AND {month_range('o', 3)}) SELECT r.amt / NULLIF(g.gmv, 0) FROM r CROSS JOIN g",
            ),
        ],
        dimensions=["channel_name"],
        min_queries=1,
    ),
    case(
        "H-TR-07",
        "二季度新客结构质量",
        "tradeoff",
        [turn("2025 年第二季度新客 GMV 下降但客单价上升，增长质量怎么样？")],
        [
            fact(
                "new_gmv_q1_q2",
                "SELECT SUM(CASE WHEN quarter(order_date_key) = 1 "
                "AND is_new_user THEN pay_amount ELSE 0 END), "
                "SUM(CASE WHEN quarter(order_date_key) = 2 "
                "AND is_new_user THEN pay_amount ELSE 0 END) "
                "FROM fact_order "
                f"WHERE {order_filter()} AND order_date_key BETWEEN DATE '2025-01-01' "
                "AND DATE '2025-06-30'",
            ),
            fact(
                "new_aov_q1_q2",
                "SELECT quarter(order_date_key), "
                "SUM(CASE WHEN is_new_user THEN pay_amount ELSE 0 END) "
                "/ NULLIF(COUNT(DISTINCT CASE WHEN is_new_user THEN order_id END), 0) "
                "FROM fact_order "
                f"WHERE {order_filter()} AND order_date_key BETWEEN DATE '2025-01-01' "
                "AND DATE '2025-06-30' GROUP BY 1 ORDER BY 1",
            ),
        ],
        min_queries=1,
    ),
    case(
        "H-TR-08",
        "品类退款质量对比",
        "tradeoff",
        [turn("数码和食品，哪个品类退款质量更差？")],
        [
            fact(
                "digital_2025_refund_rate",
                "WITH r AS (SELECT SUM(r.refund_amount) AS amt FROM fact_refund r "
                "JOIN fact_order_item i ON r.order_item_id = i.order_item_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {refund_filter('r')} AND p.category_name = '数码' "
                f"AND {refund_time_2025('r')}), "
                "g AS (SELECT SUM(o.pay_amount) AS gmv FROM fact_order o "
                "JOIN fact_order_item i ON o.order_id = i.order_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {order_filter('o')} AND p.category_name = '数码' "
                "AND o.order_date_key BETWEEN DATE '2025-01-01' AND DATE '2025-12-31') "
                "SELECT r.amt / NULLIF(g.gmv, 0) FROM r CROSS JOIN g",
            ),
            fact(
                "food_2025_refund_rate",
                "WITH r AS (SELECT SUM(r.refund_amount) AS amt FROM fact_refund r "
                "JOIN fact_order_item i ON r.order_item_id = i.order_item_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {refund_filter('r')} AND p.category_name = '食品' "
                f"AND {refund_time_2025('r')}), "
                "g AS (SELECT SUM(o.pay_amount) AS gmv FROM fact_order o "
                "JOIN fact_order_item i ON o.order_id = i.order_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {order_filter('o')} AND p.category_name = '食品' "
                "AND o.order_date_key BETWEEN DATE '2025-01-01' AND DATE '2025-12-31') "
                "SELECT r.amt / NULLIF(g.gmv, 0) FROM r CROSS JOIN g",
            ),
        ],
        dimensions=["category_name"],
        min_queries=1,
    ),
    # Ambiguous
    case(
        "H-AM-01",
        "相对时间经营情况",
        "ambiguous",
        [turn("最近经营情况怎么样？", "clarify")],
        min_queries=0,
    ),
    case(
        "H-AM-02",
        "指代渠道问题",
        "ambiguous",
        [turn("这个渠道最近怎么样？", "clarify")],
        min_queries=0,
    ),
    case(
        "H-AM-03",
        "今年渠道表现",
        "ambiguous",
        [turn("帮我看下今年各渠道表现。", "clarify")],
        min_queries=0,
    ),
]


def main() -> None:
    suite = {
        "name": "business_holdout",
        "version": "v1",
        "description": (
            "Frozen 14-case business holdout. Do not tune prompts/templates on "
            "these failures; use only for generalization."
        ),
        "cases": CASES,
    }
    SUITE_PATH.write_text(
        json.dumps(suite, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    counts = Counter(c["category"] for c in CASES)
    print(f"wrote {SUITE_PATH} ({len(CASES)} cases)")
    print("categories:", dict(sorted(counts.items())))


if __name__ == "__main__":
    main()
