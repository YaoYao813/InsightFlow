"""Build the 24-case business-conversation evaluation suite.

Usage:
    python scripts/build_business_suite.py
    python -m app.evals.business --suite business
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUITE_PATH = ROOT / "app" / "evals" / "suites" / "business.json"

START = "DATE '2025-01-01'"
END = "DATE '2025-12-31'"
NOT_CANCELLED = "order_status <> 'cancelled'"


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


def scalar(sql: str) -> str:
    return f"{sql}"


CASES = [
    # Multi-turn
    case(
        "B-MT-01",
        "渠道 GMV 追问新客",
        "multi_turn",
        [turn("2025 年 11 月各渠道 GMV 是多少？"), turn("那新客呢？")],
        [
            fact(
                "nov_new_gmv",
                "SELECT SUM(CASE WHEN is_new_user THEN pay_amount ELSE 0 END) "
                f"FROM fact_order WHERE {NOT_CANCELLED} "
                "AND order_date_key BETWEEN DATE '2025-11-01' AND DATE '2025-11-30'",
            ),
            fact(
                "nov_new_top_channel",
                "SELECT c.channel_name, "
                "SUM(CASE WHEN o.is_new_user THEN o.pay_amount ELSE 0 END) AS v "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE o.{NOT_CANCELLED} "
                "AND o.order_date_key BETWEEN DATE '2025-11-01' AND DATE '2025-11-30' "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["channel_name"],
        min_queries=2,
    ),
    case(
        "B-MT-02",
        "月度增长追问渠道拆分",
        "multi_turn",
        [turn("2025 年 11 月 GMV 比 10 月增长了多少百分比？"), turn("按渠道拆一下。")],
        [
            fact(
                "nov_oct_growth",
                "SELECT (nov.gmv - oct.gmv) / NULLIF(oct.gmv, 0) "
                "FROM (SELECT SUM(pay_amount) AS gmv FROM fact_order "
                f"WHERE {NOT_CANCELLED} AND order_date_key BETWEEN DATE '2025-11-01' "
                "AND DATE '2025-11-30') nov CROSS JOIN "
                "(SELECT SUM(pay_amount) AS gmv FROM fact_order "
                f"WHERE {NOT_CANCELLED} AND order_date_key BETWEEN DATE '2025-10-01' "
                "AND DATE '2025-10-31') oct",
            ),
            fact(
                "nov_top_channel_growth",
                "WITH m AS (SELECT c.channel_name, "
                "SUM(CASE WHEN month(o.order_date_key) = 10 "
                "THEN o.pay_amount ELSE 0 END) AS oct_gmv, "
                "SUM(CASE WHEN month(o.order_date_key) = 11 "
                "THEN o.pay_amount ELSE 0 END) AS nov_gmv "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE o.{NOT_CANCELLED} "
                "AND o.order_date_key BETWEEN DATE '2025-10-01' AND DATE '2025-11-30' "
                "GROUP BY 1) SELECT channel_name, nov_gmv - oct_gmv AS v FROM m "
                "ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["channel_name"],
        min_queries=2,
        tags=["context"],
    ),
    case(
        "B-MT-03",
        "退款品类追问原因",
        "multi_turn",
        [turn("2025 年退款金额最高的品类是哪个？"), turn("它的退款原因呢？")],
        [
            fact(
                "top_refund_category",
                "SELECT p.category_name, SUM(r.refund_amount) AS v "
                "FROM fact_refund r JOIN fact_order_item i ON r.order_item_id = i.order_item_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                "WHERE r.refund_status = 'success' "
                "AND r.refund_time >= TIMESTAMP '2025-01-01 00:00:00' "
                "AND r.refund_time < TIMESTAMP '2026-01-01 00:00:00' "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
            fact(
                "top_refund_reason",
                "SELECT r.refund_reason, SUM(r.refund_amount) AS v "
                "FROM fact_refund r JOIN fact_order_item i ON r.order_item_id = i.order_item_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                "WHERE r.refund_status = 'success' AND p.category_name = '数码' "
                "AND r.refund_time >= TIMESTAMP '2025-01-01 00:00:00' "
                "AND r.refund_time < TIMESTAMP '2026-01-01 00:00:00' "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["category_name"],
        min_queries=2,
        tags=["context"],
    ),
    case(
        "B-MT-04",
        "季度渠道追问增长过滤",
        "multi_turn",
        [turn("2025 年第四季度各渠道 GMV 是多少？"), turn("只看增长超过 50% 的渠道。")],
        [
            fact(
                "q4_growth_channels",
                "WITH q AS (SELECT c.channel_name, "
                "SUM(CASE WHEN quarter(o.order_date_key) = 3 THEN o.pay_amount ELSE 0 END) AS q3, "
                "SUM(CASE WHEN quarter(o.order_date_key) = 4 THEN o.pay_amount ELSE 0 END) AS q4 "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE o.{NOT_CANCELLED} "
                "AND o.order_date_key BETWEEN DATE '2025-07-01' AND DATE '2025-12-31' "
                "GROUP BY 1) SELECT COUNT(*) FROM q WHERE (q4 - q3) / NULLIF(q3, 0) > 0.5",
                terms=["活动会场", "社交媒体", "搜索引擎"],
            ),
        ],
        dimensions=["channel_name"],
        min_queries=2,
        tags=["context", "filter"],
    ),
    case(
        "B-MT-05",
        "活动会场追问投放",
        "multi_turn",
        [turn("2025 年 11 月活动会场的 GMV 和退款率是多少？"), turn("值得继续投吗？")],
        [
            fact(
                "activity_nov_gmv",
                "SELECT SUM(o.pay_amount) FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE o.{NOT_CANCELLED} AND c.channel_name = '活动会场' "
                "AND o.order_date_key BETWEEN DATE '2025-11-01' AND DATE '2025-11-30'",
            ),
            fact(
                "activity_nov_refund_rate",
                "WITH r AS (SELECT SUM(r.refund_amount) AS amt "
                "FROM fact_refund r JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                "WHERE r.refund_status = 'success' AND c.channel_name = '活动会场' "
                "AND r.refund_time >= TIMESTAMP '2025-11-01 00:00:00' "
                "AND r.refund_time < TIMESTAMP '2025-12-01 00:00:00'), "
                "g AS (SELECT SUM(o.pay_amount) AS gmv FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE o.{NOT_CANCELLED} AND c.channel_name = '活动会场' "
                "AND o.order_date_key BETWEEN DATE '2025-11-01' AND DATE '2025-11-30') "
                "SELECT r.amt / NULLIF(g.gmv, 0) FROM r CROSS JOIN g",
            ),
        ],
        dimensions=["channel_name"],
        min_queries=2,
        tags=["context", "tradeoff"],
    ),
    case(
        "B-MT-06",
        "新客追问老客",
        "multi_turn",
        [turn("2025 年 11 月新客 GMV 是多少？"), turn("老客呢？")],
        [
            fact(
                "nov_new_gmv",
                "SELECT SUM(CASE WHEN is_new_user THEN pay_amount ELSE 0 END) "
                f"FROM fact_order WHERE {NOT_CANCELLED} "
                "AND order_date_key BETWEEN DATE '2025-11-01' AND DATE '2025-11-30'",
            ),
            fact(
                "nov_old_gmv",
                "SELECT SUM(CASE WHEN NOT is_new_user THEN pay_amount ELSE 0 END) "
                f"FROM fact_order WHERE {NOT_CANCELLED} "
                "AND order_date_key BETWEEN DATE '2025-11-01' AND DATE '2025-11-30'",
            ),
        ],
        min_queries=2,
        tags=["context"],
    ),
    case(
        "B-MT-07",
        "订单数追问客单价",
        "multi_turn",
        [turn("2025 年各渠道订单数是多少？"), turn("客单价也一起看。")],
        [
            fact(
                "nov_top_order_channel",
                "SELECT c.channel_name, COUNT(DISTINCT o.order_id) AS v "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE o.{NOT_CANCELLED} "
                "AND o.order_date_key BETWEEN DATE '2025-01-01' AND DATE '2025-12-31' "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
            fact(
                "nov_top_aov_channel",
                "SELECT c.channel_name, "
                "SUM(o.pay_amount) / NULLIF(COUNT(DISTINCT o.order_id), 0) AS v "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE o.{NOT_CANCELLED} "
                "AND o.order_date_key BETWEEN DATE '2025-01-01' AND DATE '2025-12-31' "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["channel_name"],
        min_queries=2,
        tags=["context"],
    ),
    case(
        "B-MT-08",
        "品类销量追问退款",
        "multi_turn",
        [turn("2025 年销量最高的品类是哪个？"), turn("它的退款金额呢？")],
        [
            fact(
                "top_qty_category",
                "SELECT p.category_name, SUM(i.quantity) AS v "
                "FROM fact_order_item i JOIN fact_order o ON i.order_id = o.order_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE o.{NOT_CANCELLED} AND o.order_date_key BETWEEN {START} AND {END} "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
            fact(
                "food_refund",
                "SELECT SUM(r.refund_amount) FROM fact_refund r "
                "JOIN fact_order_item i ON r.order_item_id = i.order_item_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                "WHERE r.refund_status = 'success' AND p.category_name = '食品' "
                "AND r.refund_time >= TIMESTAMP '2025-01-01 00:00:00' "
                "AND r.refund_time < TIMESTAMP '2026-01-01 00:00:00'",
            ),
        ],
        dimensions=["category_name"],
        min_queries=2,
        tags=["context"],
    ),
    # Attribution
    case(
        "B-AT-01",
        "渠道下降归因",
        "attribution",
        [turn("对比 2025 年 11 月和 12 月，哪个渠道 GMV 下降最多？为什么？")],
        [
            fact(
                "search_nov_gmv",
                "SELECT SUM(o.pay_amount) FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE o.{NOT_CANCELLED} AND c.channel_name = '搜索引擎' "
                "AND o.order_date_key BETWEEN DATE '2025-11-01' AND DATE '2025-11-30'",
            ),
            fact(
                "search_dec_gmv",
                "SELECT SUM(o.pay_amount) FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE o.{NOT_CANCELLED} AND c.channel_name = '搜索引擎' "
                "AND o.order_date_key BETWEEN DATE '2025-12-01' AND DATE '2025-12-31'",
            ),
            fact(
                "search_nov_orders",
                "SELECT COUNT(DISTINCT o.order_id) FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE o.{NOT_CANCELLED} AND c.channel_name = '搜索引擎' "
                "AND o.order_date_key BETWEEN DATE '2025-11-01' AND DATE '2025-11-30'",
            ),
            fact(
                "search_dec_orders",
                "SELECT COUNT(DISTINCT o.order_id) FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE o.{NOT_CANCELLED} AND c.channel_name = '搜索引擎' "
                "AND o.order_date_key BETWEEN DATE '2025-12-01' AND DATE '2025-12-31'",
            ),
        ],
        dimensions=["channel_name"],
        tags=["attribution", "join"],
    ),
    case(
        "B-AT-02",
        "退款率上升归因",
        "attribution",
        [turn("2025 年 11 月退款率为什么上升？拆到渠道和退款原因。")],
        [
            fact(
                "oct_refund_rate",
                "WITH r AS (SELECT SUM(refund_amount) AS amt "
                "FROM fact_refund WHERE refund_status = 'success' "
                "AND refund_time >= TIMESTAMP '2025-10-01 00:00:00' "
                "AND refund_time < TIMESTAMP '2025-11-01 00:00:00'), "
                "g AS (SELECT SUM(pay_amount) AS gmv FROM fact_order "
                f"WHERE {NOT_CANCELLED} "
                "AND order_date_key BETWEEN DATE '2025-10-01' AND DATE '2025-10-31') "
                "SELECT r.amt / NULLIF(g.gmv, 0) FROM r CROSS JOIN g",
            ),
            fact(
                "nov_refund_rate",
                "WITH r AS (SELECT SUM(refund_amount) AS amt "
                "FROM fact_refund WHERE refund_status = 'success' "
                "AND refund_time >= TIMESTAMP '2025-11-01 00:00:00' "
                "AND refund_time < TIMESTAMP '2025-12-01 00:00:00'), "
                "g AS (SELECT SUM(pay_amount) AS gmv FROM fact_order "
                f"WHERE {NOT_CANCELLED} "
                "AND order_date_key BETWEEN DATE '2025-11-01' AND DATE '2025-11-30') "
                "SELECT r.amt / NULLIF(g.gmv, 0) FROM r CROSS JOIN g",
            ),
            fact(
                "nov_top_refund_channel",
                "SELECT c.channel_name, SUM(r.refund_amount) AS v "
                "FROM fact_refund r JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                "WHERE r.refund_status = 'success' "
                "AND r.refund_time >= TIMESTAMP '2025-11-01 00:00:00' "
                "AND r.refund_time < TIMESTAMP '2025-12-01 00:00:00' "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
            fact(
                "nov_top_refund_reason",
                "SELECT refund_reason, SUM(refund_amount) AS v "
                "FROM fact_refund WHERE refund_status = 'success' "
                "AND refund_time >= TIMESTAMP '2025-11-01 00:00:00' "
                "AND refund_time < TIMESTAMP '2025-12-01 00:00:00' "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["channel_name", "refund_reason"],
        tags=["attribution", "join"],
    ),
    case(
        "B-AT-03",
        "新客增长归因",
        "attribution",
        [turn("2025 年第四季度新客 GMV 增长主要来自哪个渠道？")],
        [
            fact(
                "q4_new_info_growth",
                "SELECT SUM(CASE WHEN quarter(order_date_key) = 4 "
                "THEN pay_amount ELSE 0 END) - SUM(CASE WHEN quarter(order_date_key) = 3 "
                "THEN pay_amount ELSE 0 END) FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE o.{NOT_CANCELLED} AND o.is_new_user AND c.channel_name = '信息流广告' "
                "AND o.order_date_key BETWEEN DATE '2025-07-01' AND DATE '2025-12-31'",
                terms=["信息流广告"],
            ),
        ],
        dimensions=["channel_name"],
        tags=["attribution", "join"],
    ),
    case(
        "B-AT-04",
        "退款品类原因归因",
        "attribution",
        [turn("2025 年退款金额最高的品类是什么？主要退款原因是什么？")],
        [
            fact(
                "top_refund_category",
                "SELECT p.category_name, SUM(r.refund_amount) AS v "
                "FROM fact_refund r JOIN fact_order_item i ON r.order_item_id = i.order_item_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                "WHERE r.refund_status = 'success' "
                "AND r.refund_time >= TIMESTAMP '2025-01-01 00:00:00' "
                "AND r.refund_time < TIMESTAMP '2026-01-01 00:00:00' "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
            fact(
                "home_top_reason",
                "SELECT r.refund_reason, SUM(r.refund_amount) AS v "
                "FROM fact_refund r JOIN fact_order_item i ON r.order_item_id = i.order_item_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                "WHERE r.refund_status = 'success' AND p.category_name = '数码' "
                "AND r.refund_time >= TIMESTAMP '2025-01-01 00:00:00' "
                "AND r.refund_time < TIMESTAMP '2026-01-01 00:00:00' "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["category_name"],
        tags=["attribution", "join"],
    ),
    case(
        "B-AT-05",
        "GMV 增长渠道归因",
        "attribution",
        [turn("2025 年 11 月 GMV 相比 10 月增长最多的是哪个渠道？")],
        [
            fact(
                "natural_nov_growth",
                "SELECT SUM(CASE WHEN month(o.order_date_key) = 11 "
                "THEN o.pay_amount ELSE 0 END) - SUM(CASE WHEN month(o.order_date_key) = 10 "
                "THEN o.pay_amount ELSE 0 END) FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE o.{NOT_CANCELLED} AND c.channel_name = '自然流量' "
                "AND o.order_date_key BETWEEN DATE '2025-10-01' AND DATE '2025-11-30'",
                terms=["自然流量"],
            ),
        ],
        dimensions=["channel_name"],
        tags=["attribution", "join"],
    ),
    case(
        "B-AT-06",
        "活动会场退款归因",
        "attribution",
        [turn("2025 年活动会场的退款率为什么偏高？")],
        [
            fact(
                "activity_refund_rate",
                "WITH r AS (SELECT SUM(r.refund_amount) AS amt "
                "FROM fact_refund r JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                "WHERE r.refund_status = 'success' AND c.channel_name = '活动会场' "
                "AND r.refund_time >= TIMESTAMP '2025-01-01 00:00:00' "
                "AND r.refund_time < TIMESTAMP '2026-01-01 00:00:00'), "
                "g AS (SELECT SUM(o.pay_amount) AS gmv FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE o.{NOT_CANCELLED} AND c.channel_name = '活动会场' "
                "AND o.order_date_key BETWEEN DATE '2025-01-01' AND DATE '2025-12-31') "
                "SELECT r.amt / NULLIF(g.gmv, 0) FROM r CROSS JOIN g",
            ),
            fact(
                "activity_top_reason",
                "SELECT r.refund_reason, SUM(r.refund_amount) AS v "
                "FROM fact_refund r JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                "WHERE r.refund_status = 'success' AND c.channel_name = '活动会场' "
                "AND r.refund_time >= TIMESTAMP '2025-01-01 00:00:00' "
                "AND r.refund_time < TIMESTAMP '2026-01-01 00:00:00' "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["channel_name", "refund_reason"],
        tags=["attribution", "join"],
    ),
    # Trade-offs
    case(
        "B-TR-01",
        "GMV 与退款冲突",
        "tradeoff",
        [turn("2025 年 11 月 GMV 涨但退款率也涨，哪个影响更大？")],
        [
            fact(
                "nov_gmv",
                f"SELECT SUM(pay_amount) FROM fact_order WHERE {NOT_CANCELLED} "
                "AND order_date_key BETWEEN DATE '2025-11-01' AND DATE '2025-11-30'",
            ),
            fact(
                "nov_refund",
                "SELECT SUM(refund_amount) FROM fact_refund "
                "WHERE refund_status = 'success' "
                "AND refund_time >= TIMESTAMP '2025-11-01 00:00:00' "
                "AND refund_time < TIMESTAMP '2025-12-01 00:00:00'",
            ),
            fact(
                "nov_net_gmv",
                "SELECT (SELECT SUM(pay_amount) FROM fact_order "
                f"WHERE {NOT_CANCELLED} AND order_date_key BETWEEN DATE '2025-11-01' "
                "AND DATE '2025-11-30') - (SELECT SUM(refund_amount) FROM fact_refund "
                "WHERE refund_status = 'success' AND refund_time >= TIMESTAMP '2025-11-01' "
                "AND refund_time < TIMESTAMP '2025-12-01 00:00:00')",
            ),
        ],
        tags=["tradeoff"],
    ),
    case(
        "B-TR-02",
        "活动会场投放判断",
        "tradeoff",
        [turn("2025 年活动会场 GMV 高但退款率也高，值得继续投吗？")],
        [
            fact(
                "activity_gmv",
                "SELECT SUM(o.pay_amount) FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE o.{NOT_CANCELLED} AND c.channel_name = '活动会场' "
                "AND o.order_date_key BETWEEN DATE '2025-01-01' AND DATE '2025-12-31'",
            ),
            fact(
                "activity_refund_rate",
                "WITH r AS (SELECT SUM(r.refund_amount) AS amt "
                "FROM fact_refund r JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                "WHERE r.refund_status = 'success' AND c.channel_name = '活动会场' "
                "AND r.refund_time >= TIMESTAMP '2025-01-01 00:00:00' "
                "AND r.refund_time < TIMESTAMP '2026-01-01 00:00:00'), "
                "g AS (SELECT SUM(o.pay_amount) AS gmv FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE o.{NOT_CANCELLED} AND c.channel_name = '活动会场' "
                "AND o.order_date_key BETWEEN DATE '2025-01-01' AND DATE '2025-12-31') "
                "SELECT r.amt / NULLIF(g.gmv, 0) FROM r CROSS JOIN g",
            ),
        ],
        tags=["tradeoff"],
    ),
    case(
        "B-TR-03",
        "新客增长质量",
        "tradeoff",
        [turn("2025 年第四季度新客 GMV 增长但新客订单数下降，增长质量怎么样？")],
        [
            fact(
                "q3_new_gmv",
                "SELECT SUM(CASE WHEN is_new_user THEN pay_amount ELSE 0 END) "
                f"FROM fact_order WHERE {NOT_CANCELLED} "
                "AND order_date_key BETWEEN DATE '2025-07-01' AND DATE '2025-09-30'",
            ),
            fact(
                "q4_new_gmv",
                "SELECT SUM(CASE WHEN is_new_user THEN pay_amount ELSE 0 END) "
                f"FROM fact_order WHERE {NOT_CANCELLED} "
                "AND order_date_key BETWEEN DATE '2025-10-01' AND DATE '2025-12-31'",
            ),
            fact(
                "q4_new_orders",
                "SELECT COUNT(DISTINCT order_id) FROM fact_order "
                f"WHERE {NOT_CANCELLED} AND is_new_user "
                "AND order_date_key BETWEEN DATE '2025-10-01' AND DATE '2025-12-31'",
            ),
        ],
        tags=["tradeoff", "metric"],
    ),
    case(
        "B-TR-04",
        "渠道质量对比",
        "tradeoff",
        [turn("信息流广告和自然流量，哪个渠道质量更好？")],
        [
            fact(
                "info_refund_rate",
                "WITH r AS (SELECT SUM(r.refund_amount) AS amt "
                "FROM fact_refund r JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                "WHERE r.refund_status = 'success' AND c.channel_name = '信息流广告' "
                "AND r.refund_time >= TIMESTAMP '2025-01-01 00:00:00' "
                "AND r.refund_time < TIMESTAMP '2026-01-01 00:00:00'), "
                "g AS (SELECT SUM(o.pay_amount) AS gmv FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE o.{NOT_CANCELLED} AND c.channel_name = '信息流广告' "
                "AND o.order_date_key BETWEEN DATE '2025-01-01' AND DATE '2025-12-31') "
                "SELECT r.amt / NULLIF(g.gmv, 0) FROM r CROSS JOIN g",
            ),
            fact(
                "natural_refund_rate",
                "WITH r AS (SELECT SUM(r.refund_amount) AS amt "
                "FROM fact_refund r JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                "WHERE r.refund_status = 'success' AND c.channel_name = '自然流量' "
                "AND r.refund_time >= TIMESTAMP '2025-01-01 00:00:00' "
                "AND r.refund_time < TIMESTAMP '2026-01-01 00:00:00'), "
                "g AS (SELECT SUM(o.pay_amount) AS gmv FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE o.{NOT_CANCELLED} AND c.channel_name = '自然流量' "
                "AND o.order_date_key BETWEEN DATE '2025-01-01' AND DATE '2025-12-31') "
                "SELECT r.amt / NULLIF(g.gmv, 0) FROM r CROSS JOIN g",
            ),
        ],
        tags=["tradeoff", "join"],
    ),
    case(
        "B-TR-05",
        "客单价与订单量权衡",
        "tradeoff",
        [turn("2025 年 11 月搜索引擎客单价高但订单少，应该优先扩量吗？")],
        [
            fact(
                "search_nov_aov",
                "SELECT SUM(o.pay_amount) "
                "/ NULLIF(COUNT(DISTINCT o.order_id), 0) "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE o.{NOT_CANCELLED} AND c.channel_name = '搜索引擎' "
                "AND o.order_date_key BETWEEN DATE '2025-11-01' AND DATE '2025-11-30'",
            ),
            fact(
                "natural_nov_orders",
                "SELECT COUNT(DISTINCT o.order_id) FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE o.{NOT_CANCELLED} AND c.channel_name = '自然流量' "
                "AND o.order_date_key BETWEEN DATE '2025-11-01' AND DATE '2025-11-30'",
            ),
        ],
        tags=["tradeoff"],
    ),
    case(
        "B-TR-06",
        "退款金额与订单量优先级",
        "tradeoff",
        [turn("退款金额最高的品类和订单数最多的品类，哪个优先处理？")],
        [
            fact(
                "top_refund_amount_category",
                "SELECT p.category_name, SUM(r.refund_amount) AS v "
                "FROM fact_refund r JOIN fact_order_item i "
                "ON r.order_item_id = i.order_item_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                "WHERE r.refund_status = 'success' "
                "AND r.refund_time >= TIMESTAMP '2025-01-01 00:00:00' "
                "AND r.refund_time < TIMESTAMP '2026-01-01 00:00:00' "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
            fact(
                "top_order_category",
                "SELECT p.category_name, COUNT(DISTINCT o.order_id) AS v "
                "FROM fact_order o JOIN fact_order_item i ON o.order_id = i.order_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE o.{NOT_CANCELLED} AND o.order_date_key BETWEEN {START} AND {END} "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        tags=["tradeoff", "join"],
    ),
    # Ambiguous
    case(
        "B-AM-01",
        "最近经营情况",
        "ambiguous",
        [turn("最近的经营情况怎么样？", "clarify")],
        min_queries=0,
        tags=["clarify"],
    ),
    case(
        "B-AM-02",
        "指代缺失的渠道问题",
        "ambiguous",
        [turn("这个渠道是不是有问题？", "clarify")],
        min_queries=0,
        tags=["clarify", "context"],
    ),
    case(
        "B-AM-03",
        "超出数据范围的时间",
        "ambiguous",
        [turn("帮我看下上周。", "clarify")],
        min_queries=0,
        tags=["clarify", "time_range"],
    ),
    case(
        "B-AM-04",
        "无数据支撑的暴跌归因",
        "ambiguous",
        [turn("为什么昨天订单暴跌？", "clarify")],
        min_queries=0,
        tags=["clarify", "attribution", "time_range"],
    ),
]


def main() -> None:
    assert len(CASES) == 24, len(CASES)
    keys = [item["case_key"] for item in CASES]
    assert len(keys) == len(set(keys))
    payload = {
        "name": "business",
        "version": "v1",
        "description": (
            "24 realistic business conversations: multi-turn, attribution, "
            "trade-offs and ambiguity."
        ),
        "cases": CASES,
    }
    SUITE_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"written {SUITE_PATH} ({len(CASES)} cases)")
    print(Counter(item["category"] for item in CASES))


if __name__ == "__main__":
    main()
