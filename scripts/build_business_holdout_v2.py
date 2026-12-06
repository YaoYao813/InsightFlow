"""Build the unseen business holdout v2.

This suite is created after the 26-case holdout was used as a regression set.
Do not tune prompts/templates on these cases; use only for generalization.

Usage:
    python scripts/build_business_holdout_v2.py
    python -m app.evals.business --suite business_holdout_v2
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUITE_PATH = ROOT / "app" / "evals" / "suites" / "business_holdout_v2.json"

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
    end = {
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
    return (
        f"{prefix}order_date_key BETWEEN DATE '2025-{month:02d}-01' "
        f"AND DATE '2025-{month:02d}-{end}'"
    )


def refund_month_range(alias: str, month: int) -> str:
    prefix = f"{alias}." if alias else ""
    if month == 12:
        return (
            f"{prefix}refund_time >= TIMESTAMP '2025-12-01 00:00:00' "
            f"AND {prefix}refund_time < TIMESTAMP '2026-01-01 00:00:00'"
        )
    return (
        f"{prefix}refund_time >= TIMESTAMP '2025-{month:02d}-01 00:00:00' "
        f"AND {prefix}refund_time < TIMESTAMP '2025-{month + 1:02d}-01 00:00:00'"
    )


CASES = [
    # Multi-turn
    case(
        "V2-MT-01",
        "六月渠道追问退款率",
        "multi_turn",
        [turn("2025 年 6 月各渠道 GMV 是多少？"), turn("退款率也一起看。")],
        [
            fact(
                "jun_top_channel_gmv",
                "SELECT c.channel_name, SUM(o.pay_amount) AS v "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND {month_range('o', 6)} "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
            fact(
                "jun_top_channel_refund_rate",
                "WITH r AS (SELECT c.channel_name, SUM(r.refund_amount) AS amt "
                "FROM fact_refund r JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {refund_filter('r')} AND {refund_month_range('r', 6)} GROUP BY 1), "
                "g AS (SELECT c.channel_name, SUM(o.pay_amount) AS gmv "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND {month_range('o', 6)} GROUP BY 1) "
                "SELECT r.channel_name, r.amt / NULLIF(g.gmv, 0) "
                "FROM r JOIN g USING (channel_name) ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["channel_name"],
        min_queries=2,
    ),
    case(
        "V2-MT-02",
        "六月到七月下降追问品类",
        "multi_turn",
        [
            turn("2025 年 7 月 GMV 比 6 月下降了多少百分比？"),
            turn("按品类拆一下，为什么？"),
        ],
        [
            fact(
                "jun_jul_growth",
                "SELECT (jul.gmv - jun.gmv) / NULLIF(jun.gmv, 0) "
                "FROM (SELECT SUM(pay_amount) AS gmv FROM fact_order "
                f"WHERE {order_filter()} AND {month_range('', 7)}) jul CROSS JOIN "
                "(SELECT SUM(pay_amount) AS gmv FROM fact_order "
                f"WHERE {order_filter()} AND {month_range('', 6)}) jun",
            ),
            fact(
                "jun_jul_top_category_decline",
                "WITH m AS (SELECT p.category_name, "
                "SUM(CASE WHEN month(o.order_date_key) = 6 THEN o.pay_amount ELSE 0 END) AS jun, "
                "SUM(CASE WHEN month(o.order_date_key) = 7 THEN o.pay_amount ELSE 0 END) AS jul "
                "FROM fact_order o JOIN fact_order_item i ON o.order_id = i.order_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {order_filter('o')} AND o.order_date_key BETWEEN DATE '2025-06-01' "
                "AND DATE '2025-07-31' GROUP BY 1) "
                "SELECT category_name, jul - jun AS v FROM m ORDER BY 2 ASC LIMIT 1",
            ),
        ],
        dimensions=["category_name"],
        min_queries=2,
    ),
    case(
        "V2-MT-03",
        "二季度用户等级追问退款",
        "multi_turn",
        [turn("2025 年第二季度各用户等级 GMV 是多少？"), turn("退款金额呢？")],
        [
            fact(
                "q2_top_level_gmv",
                "SELECT u.user_level, SUM(o.pay_amount) AS v "
                "FROM fact_order o JOIN dim_user u ON o.user_id = u.user_id "
                f"WHERE {order_filter('o')} AND o.order_date_key BETWEEN DATE '2025-04-01' "
                "AND DATE '2025-06-30' GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
            fact(
                "q2_top_level_refund",
                "SELECT u.user_level, SUM(r.refund_amount) AS v FROM fact_refund r "
                "JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_user u ON o.user_id = u.user_id "
                f"WHERE {refund_filter('r')} AND r.refund_time >= TIMESTAMP '2025-04-01 00:00:00' "
                "AND r.refund_time < TIMESTAMP '2025-07-01 00:00:00' "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["user_level"],
        min_queries=2,
    ),
    case(
        "V2-MT-04",
        "八月品牌退款追问原因",
        "multi_turn",
        [turn("2025 年 8 月退款金额最高的品牌是什么？"), turn("它的退款原因呢？")],
        [
            fact(
                "aug_top_refund_brand",
                "SELECT p.brand, SUM(r.refund_amount) AS v FROM fact_refund r "
                "JOIN fact_order_item i ON r.order_item_id = i.order_item_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {refund_filter('r')} AND {refund_month_range('r', 8)} "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
            fact(
                "aug_brand_top_reason",
                "SELECT r.refund_reason, SUM(r.refund_amount) AS v FROM fact_refund r "
                "JOIN fact_order_item i ON r.order_item_id = i.order_item_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {refund_filter('r')} AND p.brand = '素研' "
                f"AND {refund_month_range('r', 8)} GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["brand", "refund_reason"],
        min_queries=2,
    ),
    # Attribution
    case(
        "V2-AT-01",
        "六月到七月渠道下降",
        "attribution",
        [turn("对比 2025 年 6 月和 7 月，哪个渠道 GMV 下降最多？为什么？")],
        [
            fact(
                "jun_jul_channel_decline",
                "WITH m AS (SELECT c.channel_name, "
                "SUM(CASE WHEN month(o.order_date_key) = 6 THEN o.pay_amount ELSE 0 END) AS jun, "
                "SUM(CASE WHEN month(o.order_date_key) = 7 THEN o.pay_amount ELSE 0 END) AS jul "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND o.order_date_key BETWEEN DATE '2025-06-01' "
                "AND DATE '2025-07-31' GROUP BY 1) "
                "SELECT channel_name, jul - jun AS v FROM m ORDER BY 2 ASC LIMIT 1",
            ),
            fact(
                "info_jun_jul_levels",
                "SELECT SUM(CASE WHEN month(order_date_key) = 6 THEN pay_amount ELSE 0 END), "
                "SUM(CASE WHEN month(order_date_key) = 7 THEN pay_amount ELSE 0 END) "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND c.channel_name = '信息流广告' "
                "AND o.order_date_key BETWEEN DATE '2025-06-01' AND DATE '2025-07-31'",
                terms=["信息流广告"],
            ),
        ],
        dimensions=["channel_name"],
        min_queries=1,
    ),
    case(
        "V2-AT-02",
        "七月退款率上升",
        "attribution",
        [turn("2025 年 7 月退款率为什么上升？拆到渠道和退款原因。")],
        [
            fact(
                "jun_jul_refund_rate",
                "WITH r AS (SELECT month(refund_time) AS m, SUM(refund_amount) AS amt "
                "FROM fact_refund "
                f"WHERE {refund_filter()} AND refund_time >= TIMESTAMP '2025-06-01 00:00:00' "
                "AND refund_time < TIMESTAMP '2025-08-01 00:00:00' GROUP BY 1), "
                "g AS (SELECT month(order_date_key) AS m, SUM(pay_amount) AS gmv "
                "FROM fact_order "
                f"WHERE {order_filter()} AND order_date_key BETWEEN DATE '2025-06-01' "
                "AND DATE '2025-07-31' GROUP BY 1) "
                "SELECT r.m, r.amt / g.gmv FROM r JOIN g USING (m) ORDER BY 1",
            ),
            fact(
                "jul_top_channel_refund_rate",
                "WITH r AS (SELECT c.channel_name, SUM(r.refund_amount) AS amt "
                "FROM fact_refund r JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {refund_filter('r')} AND {refund_month_range('r', 7)} GROUP BY 1), "
                "g AS (SELECT c.channel_name, SUM(o.pay_amount) AS gmv "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND {month_range('o', 7)} GROUP BY 1) "
                "SELECT r.channel_name, r.amt / NULLIF(g.gmv, 0) "
                "FROM r JOIN g USING (channel_name) ORDER BY 2 DESC LIMIT 1",
                terms=["社交媒体"],
            ),
            fact(
                "jul_top_reason",
                "SELECT refund_reason, SUM(refund_amount) AS v FROM fact_refund "
                f"WHERE {refund_filter()} AND {refund_month_range('', 7)} "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["channel_name", "refund_reason"],
        min_queries=1,
    ),
    case(
        "V2-AT-03",
        "二季度新客品牌来源",
        "attribution",
        [turn("2025 年第二季度新客 GMV 主要来自哪个品牌？")],
        [
            fact(
                "q2_new_top_brand",
                "SELECT p.brand, SUM(CASE WHEN o.is_new_user THEN o.pay_amount ELSE 0 END) AS v "
                "FROM fact_order o JOIN fact_order_item i ON o.order_id = i.order_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {order_filter('o')} AND o.order_date_key BETWEEN DATE '2025-04-01' "
                "AND DATE '2025-06-30' GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["brand"],
        min_queries=1,
    ),
    case(
        "V2-AT-04",
        "省份退款归因",
        "attribution",
        [turn("2025 年退款金额最高的省份是什么？主要退款原因是什么？")],
        [
            fact(
                "top_refund_province",
                "SELECT o.province, SUM(r.refund_amount) AS v FROM fact_refund r "
                "JOIN fact_order o ON r.order_id = o.order_id "
                f"WHERE {refund_filter('r')} AND {refund_time_2025('r')} "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
            fact(
                "guangdong_top_reason",
                "SELECT r.refund_reason, SUM(r.refund_amount) AS v FROM fact_refund r "
                "JOIN fact_order o ON r.order_id = o.order_id "
                f"WHERE {refund_filter('r')} AND o.province = '广东省' "
                f"AND {refund_time_2025('r')} GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["province", "refund_reason"],
        min_queries=1,
    ),
    case(
        "V2-AT-05",
        "八月品类退款归因",
        "attribution",
        [turn("2025 年 8 月退款金额最高的品类是什么？主要退款原因是什么？")],
        [
            fact(
                "aug_top_refund_category",
                "SELECT p.category_name, SUM(r.refund_amount) AS v FROM fact_refund r "
                "JOIN fact_order_item i ON r.order_item_id = i.order_item_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {refund_filter('r')} AND {refund_month_range('r', 8)} "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
            fact(
                "aug_category_top_reason",
                "SELECT r.refund_reason, SUM(r.refund_amount) AS v FROM fact_refund r "
                "JOIN fact_order_item i ON r.order_item_id = i.order_item_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {refund_filter('r')} AND p.category_name = '数码' "
                f"AND {refund_month_range('r', 8)} GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["category_name", "refund_reason"],
        min_queries=1,
    ),
    # Trade-off
    case(
        "V2-TR-01",
        "七月 GMV 与退款权衡",
        "tradeoff",
        [turn("2025 年 7 月 GMV 下降但退款率上升，哪个影响更大？")],
        [
            fact(
                "jul_gmv",
                "SELECT SUM(pay_amount) FROM fact_order "
                f"WHERE {order_filter()} AND {month_range('', 7)}",
            ),
            fact(
                "jul_refund",
                "SELECT SUM(refund_amount) FROM fact_refund "
                f"WHERE {refund_filter()} AND {refund_month_range('', 7)}",
            ),
            fact(
                "jul_net_gmv",
                "SELECT (SELECT SUM(pay_amount) FROM fact_order "
                f"WHERE {order_filter()} AND {month_range('', 7)}) - "
                "(SELECT SUM(refund_amount) FROM fact_refund "
                f"WHERE {refund_filter()} AND {refund_month_range('', 7)})",
            ),
        ],
        min_queries=1,
    ),
    case(
        "V2-TR-02",
        "七月社交媒体退款率",
        "tradeoff",
        [turn("2025 年 7 月社交媒体退款率很高，值得继续投吗？")],
        [
            fact(
                "social_jul_gmv",
                "SELECT SUM(o.pay_amount) FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND c.channel_name = '社交媒体' "
                f"AND {month_range('o', 7)}",
            ),
            fact(
                "social_jul_refund_rate",
                "WITH r AS (SELECT SUM(r.refund_amount) AS amt FROM fact_refund r "
                "JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {refund_filter('r')} AND c.channel_name = '社交媒体' "
                f"AND {refund_month_range('r', 7)}), "
                "g AS (SELECT SUM(o.pay_amount) AS gmv FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND c.channel_name = '社交媒体' "
                f"AND {month_range('o', 7)}) "
                "SELECT r.amt / NULLIF(g.gmv, 0) FROM r CROSS JOIN g",
            ),
        ],
        dimensions=["channel_name"],
        min_queries=1,
    ),
    case(
        "V2-TR-03",
        "二季度品类退款质量",
        "tradeoff",
        [turn("2025 年第二季度数码和食品，哪个品类退款质量更差？")],
        [
            fact(
                "q2_digital_refund_rate",
                "WITH r AS (SELECT SUM(r.refund_amount) AS amt FROM fact_refund r "
                "JOIN fact_order_item i ON r.order_item_id = i.order_item_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {refund_filter('r')} AND p.category_name = '数码' "
                "AND r.refund_time >= TIMESTAMP '2025-04-01 00:00:00' "
                "AND r.refund_time < TIMESTAMP '2025-07-01 00:00:00'), "
                "g AS (SELECT SUM(o.pay_amount) AS gmv FROM fact_order o "
                "JOIN fact_order_item i ON o.order_id = i.order_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {order_filter('o')} AND p.category_name = '数码' "
                "AND o.order_date_key BETWEEN DATE '2025-04-01' AND DATE '2025-06-30') "
                "SELECT r.amt / NULLIF(g.gmv, 0) FROM r CROSS JOIN g",
            ),
            fact(
                "q2_food_refund_rate",
                "WITH r AS (SELECT SUM(r.refund_amount) AS amt FROM fact_refund r "
                "JOIN fact_order_item i ON r.order_item_id = i.order_item_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {refund_filter('r')} AND p.category_name = '食品' "
                "AND r.refund_time >= TIMESTAMP '2025-04-01 00:00:00' "
                "AND r.refund_time < TIMESTAMP '2025-07-01 00:00:00'), "
                "g AS (SELECT SUM(o.pay_amount) AS gmv FROM fact_order o "
                "JOIN fact_order_item i ON o.order_id = i.order_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {order_filter('o')} AND p.category_name = '食品' "
                "AND o.order_date_key BETWEEN DATE '2025-04-01' AND DATE '2025-06-30') "
                "SELECT r.amt / NULLIF(g.gmv, 0) FROM r CROSS JOIN g",
            ),
        ],
        dimensions=["category_name"],
        min_queries=1,
    ),
    case(
        "V2-TR-04",
        "八月活动会场退款率",
        "tradeoff",
        [turn("2025 年 8 月活动会场退款率是 4.7%，值得继续投吗？")],
        [
            fact(
                "aug_activity_gmv",
                "SELECT SUM(o.pay_amount) FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND c.channel_name = '活动会场' "
                f"AND {month_range('o', 8)}",
            ),
            fact(
                "aug_activity_refund_rate",
                "WITH r AS (SELECT SUM(r.refund_amount) AS amt FROM fact_refund r "
                "JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {refund_filter('r')} AND c.channel_name = '活动会场' "
                f"AND {refund_month_range('r', 8)}), "
                "g AS (SELECT SUM(o.pay_amount) AS gmv FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND c.channel_name = '活动会场' "
                f"AND {month_range('o', 8)}) "
                "SELECT r.amt / NULLIF(g.gmv, 0) FROM r CROSS JOIN g",
            ),
        ],
        dimensions=["channel_name"],
        min_queries=1,
    ),
    case(
        "V2-TR-05",
        "四季度老客增长质量",
        "tradeoff",
        [turn("2025 年第四季度老客 GMV 和订单数都增长，增长质量怎么样？")],
        [
            fact(
                "old_q3_q4_gmv",
                "SELECT SUM(CASE WHEN quarter(order_date_key) = 3 "
                "AND NOT is_new_user THEN pay_amount ELSE 0 END), "
                "SUM(CASE WHEN quarter(order_date_key) = 4 "
                "AND NOT is_new_user THEN pay_amount ELSE 0 END) "
                "FROM fact_order "
                f"WHERE {order_filter()} AND order_date_key BETWEEN DATE '2025-07-01' "
                "AND DATE '2025-12-31'",
            ),
            fact(
                "old_q3_q4_orders",
                "SELECT COUNT(DISTINCT CASE WHEN quarter(order_date_key) = 3 "
                "AND NOT is_new_user THEN order_id END), "
                "COUNT(DISTINCT CASE WHEN quarter(order_date_key) = 4 "
                "AND NOT is_new_user THEN order_id END) "
                "FROM fact_order "
                f"WHERE {order_filter()} AND order_date_key BETWEEN DATE '2025-07-01' "
                "AND DATE '2025-12-31'",
            ),
        ],
        min_queries=1,
    ),
    # Ambiguous
    case(
        "V2-AM-01",
        "最近销售",
        "ambiguous",
        [turn("看下最近的销售。", "clarify")],
        min_queries=0,
    ),
    case(
        "V2-AM-02",
        "指代品牌",
        "ambiguous",
        [turn("这个品牌怎么样？", "clarify")],
        min_queries=0,
    ),
]


def main() -> None:
    suite = {
        "name": "business_holdout_v2",
        "version": "v1",
        "description": (
            "Unseen 16-case holdout created after the first holdout became a "
            "regression set. Do not tune prompts/templates on these failures."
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
