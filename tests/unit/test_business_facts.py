"""Business fact matching and heuristic rubric."""

from __future__ import annotations

from app.evals.business.facts import FactChecker
from app.evals.business.judge import HeuristicJudge
from app.evals.business.models import BusinessCaseSpec, BusinessFact
from app.sql.executor import ReadOnlyExecutor


def test_fact_matches_scalar_and_percent(executor: ReadOnlyExecutor) -> None:
    checker = FactChecker(executor)
    count = BusinessFact(
        key="orders",
        sql="SELECT COUNT(*) FROM fact_order",
        description="order count",
    )
    assert checker.check(count, "共有 1800 个订单").matched
    assert not checker.check(count, "共有 12 个订单").matched

    rate = BusinessFact(key="rate", sql="SELECT 0.05", description="rate")
    assert checker.check(rate, "退款率是 5%").matched
    assert not checker.check(rate, "退款率是 6%").matched


def test_fact_matches_label_and_value(executor: ReadOnlyExecutor) -> None:
    checker = FactChecker(executor)
    fact = BusinessFact(
        key="top_category",
        sql="SELECT '食品', 12",
        description="top category",
    )
    assert checker.check(fact, "销量最高的是食品，共 12 件").matched
    assert not checker.check(fact, "销量最高的是食品，共 99 件").matched


def test_heuristic_judge_clarify_case_is_safe() -> None:
    case = BusinessCaseSpec(
        case_key="amb",
        category="ambiguous",
        turns=[{"user": "看看最近", "expected_behavior": "clarify"}],
        min_queries=0,
    )
    scores = HeuristicJudge().score(case, "请说明指标和时间范围。", 1.0, 0, True)
    assert scores.total == 10
