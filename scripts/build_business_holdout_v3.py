"""Build the unseen business holdout v3.

This suite is created after v2 was used for targeted follow-up work. It uses
new windows (March/September/October/November/Q3/Q4), new dimensions
(region/channel_type/province refund rate, new/old AOV) and multi-turn cases.
Do not tune prompts/templates on these cases; use only for generalization.

Usage:
    python scripts/build_business_holdout_v3.py
    python -m app.evals.business --suite business_holdout_v3
"""

from __future__ import annotations

import calendar
import json
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUITE_PATH = ROOT / "app" / "evals" / "suites" / "business_holdout_v3.json"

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


def month_range(alias: str, month: int, year: int = 2025) -> str:
    prefix = f"{alias}." if alias else ""
    last = calendar.monthrange(year, month)[1]
    return (
        f"{prefix}order_date_key BETWEEN DATE '{year}-{month:02d}-01' "
        f"AND DATE '{year}-{month:02d}-{last:02d}'"
    )


def refund_month_range(alias: str, month: int, year: int = 2025) -> str:
    prefix = f"{alias}." if alias else ""
    start = date(year, month, 1)
    end = date(year + (month == 12), month % 12 + 1, 1)
    return (
        f"{prefix}refund_time >= TIMESTAMP '{start} 00:00:00' "
        f"AND {prefix}refund_time < TIMESTAMP '{end} 00:00:00'"
    )


def order_between(alias: str, start: str, end: str) -> str:
    prefix = f"{alias}." if alias else ""
    return f"{prefix}order_date_key BETWEEN DATE '{start}' AND DATE '{end}'"


def refund_between(alias: str, start: str, end: str) -> str:
    prefix = f"{alias}." if alias else ""
    return (
        f"{prefix}refund_time >= TIMESTAMP '{start} 00:00:00' "
        f"AND {prefix}refund_time < TIMESTAMP '{end} 00:00:00'"
    )


CASES = [
    # Multi-turn
    case(
        "V3-MT-01",
        "十月区域 GMV 追问退款",
        "multi_turn",
        [turn("2025 年 10 月各区域 GMV 是多少？"), turn("退款金额也一起看。")],
        [
            fact(
                "oct_top_region_gmv",
                "SELECT u.region, SUM(o.pay_amount) AS v "
                "FROM fact_order o JOIN dim_user u ON o.user_id = u.user_id "
                f"WHERE {order_filter('o')} AND {month_range('o', 10)} "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
            fact(
                "oct_top_region_refund",
                "SELECT u.region, SUM(r.refund_amount) AS v "
                "FROM fact_refund r JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_user u ON o.user_id = u.user_id "
                f"WHERE {refund_filter('r')} AND {refund_month_range('r', 10)} "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["region"],
        min_queries=2,
    ),
    case(
        "V3-MT-02",
        "十月新客追问老客",
        "multi_turn",
        [turn("2025 年 10 月新客 GMV 是多少？"), turn("老客呢？")],
        [
            fact(
                "oct_new_gmv",
                "SELECT SUM(CASE WHEN is_new_user THEN pay_amount ELSE 0 END) "
                "FROM fact_order "
                f"WHERE {order_filter()} AND {month_range('', 10)}",
            ),
            fact(
                "oct_old_gmv",
                "SELECT SUM(CASE WHEN NOT is_new_user THEN pay_amount ELSE 0 END) "
                "FROM fact_order "
                f"WHERE {order_filter()} AND {month_range('', 10)}",
            ),
        ],
        min_queries=2,
    ),
    case(
        "V3-MT-03",
        "十一月渠道追问退款率",
        "multi_turn",
        [turn("2025 年 11 月各渠道 GMV 是多少？"), turn("退款率也一起看。")],
        [
            fact(
                "nov_top_channel_gmv",
                "SELECT c.channel_name, SUM(o.pay_amount) AS v "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND {month_range('o', 11)} "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
            fact(
                "nov_top_channel_refund_rate",
                "WITH r AS (SELECT c.channel_name, SUM(r.refund_amount) AS amt "
                "FROM fact_refund r JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {refund_filter('r')} AND {refund_month_range('r', 11)} GROUP BY 1), "
                "g AS (SELECT c.channel_name, SUM(o.pay_amount) AS gmv "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND {month_range('o', 11)} GROUP BY 1) "
                "SELECT r.channel_name, r.amt / NULLIF(g.gmv, 0) "
                "FROM r JOIN g USING (channel_name) ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["channel_name"],
        min_queries=2,
    ),
    case(
        "V3-MT-04",
        "九月区域退款追问原因",
        "multi_turn",
        [turn("2025 年 9 月退款金额最高的区域是什么？"), turn("主要原因是什么？")],
        [
            fact(
                "sep_top_refund_region",
                "SELECT u.region, SUM(r.refund_amount) AS v "
                "FROM fact_refund r JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_user u ON o.user_id = u.user_id "
                f"WHERE {refund_filter('r')} AND {refund_month_range('r', 9)} "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
            fact(
                "sep_huazhong_top_reason",
                "SELECT r.refund_reason, SUM(r.refund_amount) AS v "
                "FROM fact_refund r JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_user u ON o.user_id = u.user_id "
                f"WHERE {refund_filter('r')} AND u.region = '华中' "
                f"AND {refund_month_range('r', 9)} "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["region", "refund_reason"],
        min_queries=2,
    ),
    # Attribution
    case(
        "V3-AT-01",
        "八月到九月区域渠道下降",
        "attribution",
        [turn("2025 年 9 月 GMV 比 8 月下降明显，主要来自哪个区域和渠道？")],
        [
            fact(
                "aug_sep_gmv",
                "SELECT "
                "(SELECT SUM(pay_amount) FROM fact_order "
                f"WHERE {order_filter()} AND {month_range('', 8)}), "
                "(SELECT SUM(pay_amount) FROM fact_order "
                f"WHERE {order_filter()} AND {month_range('', 9)})",
            ),
            fact(
                "top_decline_region",
                "SELECT u.region, "
                "SUM(CASE WHEN month(o.order_date_key) = 9 THEN o.pay_amount ELSE 0 END) "
                "- SUM(CASE WHEN month(o.order_date_key) = 8 THEN o.pay_amount ELSE 0 END) AS v "
                "FROM fact_order o JOIN dim_user u ON o.user_id = u.user_id "
                f"WHERE {order_filter('o')} AND {order_between('o', '2025-08-01', '2025-09-30')} "
                "GROUP BY 1 ORDER BY 2 ASC LIMIT 1",
            ),
            fact(
                "top_decline_channel",
                "SELECT c.channel_name, "
                "SUM(CASE WHEN month(o.order_date_key) = 9 THEN o.pay_amount ELSE 0 END) "
                "- SUM(CASE WHEN month(o.order_date_key) = 8 THEN o.pay_amount ELSE 0 END) AS v "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND {order_between('o', '2025-08-01', '2025-09-30')} "
                "GROUP BY 1 ORDER BY 2 ASC LIMIT 1",
            ),
        ],
        dimensions=["region", "channel_name"],
        min_queries=1,
    ),
    case(
        "V3-AT-02",
        "十月省份退款归因",
        "attribution",
        [turn("2025 年 10 月退款金额最高的省份是什么？主要退款原因是什么？")],
        [
            fact(
                "oct_top_refund_province",
                "SELECT o.province, SUM(r.refund_amount) AS v "
                "FROM fact_refund r JOIN fact_order o ON r.order_id = o.order_id "
                f"WHERE {refund_filter('r')} AND {refund_month_range('r', 10)} "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
            fact(
                "yunnan_top_reason",
                "SELECT r.refund_reason, SUM(r.refund_amount) AS v "
                "FROM fact_refund r JOIN fact_order o ON r.order_id = o.order_id "
                f"WHERE {refund_filter('r')} AND o.province = '云南省' "
                f"AND {refund_month_range('r', 10)} "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["province", "refund_reason"],
        min_queries=1,
    ),
    case(
        "V3-AT-03",
        "四季度新客省份来源",
        "attribution",
        [turn("2025 年第四季度新客 GMV 主要来自哪个省份？")],
        [
            fact(
                "q4_new_top_province",
                "SELECT o.province, "
                "SUM(CASE WHEN o.is_new_user THEN o.pay_amount ELSE 0 END) AS v "
                "FROM fact_order o "
                f"WHERE {order_filter('o')} AND {order_between('o', '2025-10-01', '2025-12-31')} "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["province"],
        min_queries=1,
    ),
    case(
        "V3-AT-04",
        "十一月品类退款归因",
        "attribution",
        [turn("2025 年 11 月退款金额最高的品类是什么？主要退款原因是什么？")],
        [
            fact(
                "nov_top_refund_category",
                "SELECT p.category_name, SUM(r.refund_amount) AS v "
                "FROM fact_refund r "
                "JOIN fact_order_item i ON r.order_item_id = i.order_item_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {refund_filter('r')} AND {refund_month_range('r', 11)} "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
            fact(
                "home_top_reason",
                "SELECT r.refund_reason, SUM(r.refund_amount) AS v "
                "FROM fact_refund r "
                "JOIN fact_order_item i ON r.order_item_id = i.order_item_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {refund_filter('r')} AND p.category_name = '家居' "
                f"AND {refund_month_range('r', 11)} "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["category_name", "refund_reason"],
        min_queries=1,
    ),
    case(
        "V3-AT-05",
        "三季度渠道类型退款率",
        "attribution",
        [turn("2025 年第三季度哪个渠道类型的退款率最高？")],
        [
            fact(
                "q3_top_channel_type_refund_rate",
                "WITH r AS (SELECT c.channel_type, SUM(r.refund_amount) AS amt "
                "FROM fact_refund r JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {refund_filter('r')} "
                f"AND {refund_between('r', '2025-07-01', '2025-10-01')} GROUP BY 1), "
                "g AS (SELECT c.channel_type, SUM(o.pay_amount) AS gmv "
                "FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} "
                f"AND {order_between('o', '2025-07-01', '2025-09-30')} GROUP BY 1) "
                "SELECT r.channel_type, r.amt / NULLIF(g.gmv, 0) "
                "FROM r JOIN g USING (channel_type) ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["channel_type"],
        min_queries=1,
    ),
    case(
        "V3-AT-06",
        "九月省份退款率",
        "attribution",
        [turn("2025 年 9 月退款率最高的省份是什么？")],
        [
            fact(
                "sep_top_province_refund_rate",
                "WITH r AS (SELECT o.province, SUM(r.refund_amount) AS amt "
                "FROM fact_refund r JOIN fact_order o ON r.order_id = o.order_id "
                f"WHERE {refund_filter('r')} AND {refund_month_range('r', 9)} GROUP BY 1), "
                "g AS (SELECT o.province, SUM(o.pay_amount) AS gmv "
                "FROM fact_order o "
                f"WHERE {order_filter('o')} AND {month_range('o', 9)} GROUP BY 1) "
                "SELECT r.province, r.amt / NULLIF(g.gmv, 0) "
                "FROM r JOIN g USING (province) ORDER BY 2 DESC LIMIT 1",
            ),
        ],
        dimensions=["province"],
        min_queries=1,
    ),
    # Trade-off
    case(
        "V3-TR-01",
        "九月 GMV 与退款下降权衡",
        "tradeoff",
        [turn("2025 年 9 月 GMV 和退款金额都比 8 月下降，哪个影响更大？")],
        [
            fact(
                "aug_sep_gmv",
                "SELECT "
                "(SELECT SUM(pay_amount) FROM fact_order "
                f"WHERE {order_filter()} AND {month_range('', 8)}), "
                "(SELECT SUM(pay_amount) FROM fact_order "
                f"WHERE {order_filter()} AND {month_range('', 9)})",
            ),
            fact(
                "aug_sep_refund",
                "SELECT "
                "(SELECT SUM(refund_amount) FROM fact_refund "
                f"WHERE {refund_filter()} AND {refund_month_range('', 8)}), "
                "(SELECT SUM(refund_amount) FROM fact_refund "
                f"WHERE {refund_filter()} AND {refund_month_range('', 9)})",
            ),
            fact(
                "aug_sep_net_gmv",
                "SELECT "
                f"(SELECT SUM(pay_amount) FROM fact_order "
                f"WHERE {order_filter()} AND {month_range('', 8)}) "
                f"- (SELECT SUM(refund_amount) FROM fact_refund "
                f"WHERE {refund_filter()} AND {refund_month_range('', 8)}), "
                f"(SELECT SUM(pay_amount) FROM fact_order "
                f"WHERE {order_filter()} AND {month_range('', 9)}) "
                f"- (SELECT SUM(refund_amount) FROM fact_refund "
                f"WHERE {refund_filter()} AND {refund_month_range('', 9)})",
            ),
        ],
        min_queries=1,
    ),
    case(
        "V3-TR-02",
        "十月自然流量退款权衡",
        "tradeoff",
        [turn("2025 年 10 月自然流量的 GMV 和退款率怎么样，值得继续投吗？")],
        [
            fact(
                "oct_natural_gmv",
                "SELECT SUM(o.pay_amount) FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND c.channel_name = '自然流量' "
                f"AND {month_range('o', 10)}",
            ),
            fact(
                "oct_natural_refund_rate",
                "WITH r AS (SELECT SUM(r.refund_amount) AS amt FROM fact_refund r "
                "JOIN fact_order o ON r.order_id = o.order_id "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {refund_filter('r')} AND c.channel_name = '自然流量' "
                f"AND {refund_month_range('r', 10)}), "
                "g AS (SELECT SUM(o.pay_amount) AS gmv FROM fact_order o "
                "JOIN dim_channel c ON o.channel_id = c.channel_id "
                f"WHERE {order_filter('o')} AND c.channel_name = '自然流量' "
                f"AND {month_range('o', 10)}) "
                "SELECT r.amt / NULLIF(g.gmv, 0) FROM r CROSS JOIN g",
            ),
            fact(
                "oct_overall_refund_rate",
                "WITH r AS (SELECT SUM(refund_amount) AS amt FROM fact_refund "
                f"WHERE {refund_filter()} AND {refund_month_range('', 10)}), "
                "g AS (SELECT SUM(pay_amount) AS gmv FROM fact_order "
                f"WHERE {order_filter()} AND {month_range('', 10)}) "
                "SELECT r.amt / NULLIF(g.gmv, 0) FROM r CROSS JOIN g",
            ),
        ],
        dimensions=["channel_name"],
        min_queries=1,
    ),
    case(
        "V3-TR-03",
        "三季度新老客客单价",
        "tradeoff",
        [turn("2025 年第三季度新客客单价和老客客单价，哪个更高？")],
        [
            fact(
                "q3_new_aov",
                "SELECT SUM(CASE WHEN is_new_user THEN pay_amount ELSE 0 END) "
                "/ NULLIF(COUNT(DISTINCT CASE WHEN is_new_user THEN order_id END), 0) "
                "FROM fact_order "
                f"WHERE {order_filter()} AND {order_between('', '2025-07-01', '2025-09-30')}",
            ),
            fact(
                "q3_old_aov",
                "SELECT SUM(CASE WHEN NOT is_new_user THEN pay_amount ELSE 0 END) "
                "/ NULLIF(COUNT(DISTINCT CASE WHEN NOT is_new_user THEN order_id END), 0) "
                "FROM fact_order "
                f"WHERE {order_filter()} AND {order_between('', '2025-07-01', '2025-09-30')}",
            ),
        ],
        min_queries=1,
    ),
    case(
        "V3-TR-04",
        "十一月数码家电退款质量",
        "tradeoff",
        [turn("2025 年 11 月数码和家电，哪个品类退款质量更差？")],
        [
            fact(
                "nov_digital_refund_rate",
                "WITH r AS (SELECT SUM(r.refund_amount) AS amt FROM fact_refund r "
                "JOIN fact_order_item i ON r.order_item_id = i.order_item_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {refund_filter('r')} AND p.category_name = '数码' "
                f"AND {refund_month_range('r', 11)}), "
                "g AS (SELECT SUM(o.pay_amount) AS gmv FROM fact_order o "
                "JOIN fact_order_item i ON o.order_id = i.order_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {order_filter('o')} AND p.category_name = '数码' "
                f"AND {month_range('o', 11)}) "
                "SELECT r.amt / NULLIF(g.gmv, 0) FROM r CROSS JOIN g",
            ),
            fact(
                "nov_home_refund_rate",
                "WITH r AS (SELECT SUM(r.refund_amount) AS amt FROM fact_refund r "
                "JOIN fact_order_item i ON r.order_item_id = i.order_item_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {refund_filter('r')} AND p.category_name = '家电' "
                f"AND {refund_month_range('r', 11)}), "
                "g AS (SELECT SUM(o.pay_amount) AS gmv FROM fact_order o "
                "JOIN fact_order_item i ON o.order_id = i.order_id "
                "JOIN dim_product p ON i.product_id = p.product_id "
                f"WHERE {order_filter('o')} AND p.category_name = '家电' "
                f"AND {month_range('o', 11)}) "
                "SELECT r.amt / NULLIF(g.gmv, 0) FROM r CROSS JOIN g",
            ),
        ],
        dimensions=["category_name"],
        min_queries=1,
    ),
    # Ambiguous
    case(
        "V3-AM-01",
        "最近表现",
        "ambiguous",
        [turn("最近表现怎么样？", "clarify")],
        min_queries=0,
    ),
    case(
        "V3-AM-02",
        "指代区域",
        "ambiguous",
        [turn("这个区域怎么样？", "clarify")],
        min_queries=0,
    ),
]


def main() -> None:
    suite = {
        "name": "business_holdout_v3",
        "version": "v1",
        "description": (
            "Unseen 16-case holdout with new windows (Sep/Oct/Nov/Q3/Q4), region/"
            "channel_type/province-rate dimensions and new/old AOV. Do not tune "
            "prompts/templates on these failures."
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
