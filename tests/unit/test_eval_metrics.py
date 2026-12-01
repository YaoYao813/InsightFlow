"""Pure evaluation metric helpers."""

from __future__ import annotations

from decimal import Decimal

from app.evals.metrics import compute_metrics, percentile, rows_match, values_match
from app.evals.models import EvalCaseResult


def test_values_match_numeric_tolerance() -> None:
    assert values_match(Decimal("10.00"), 10.001)
    assert values_match("100.00", 100)
    assert not values_match(Decimal("10.00"), 10.02)
    assert values_match("自然流量", "自然流量")
    assert not values_match("自然流量", "广告")


def test_values_match_dates() -> None:
    assert values_match("2025-11-01", "2025-11-01")
    assert not values_match("2025-11-01", "2025-11-02")


def test_rows_match_ignores_order_by_default() -> None:
    actual = [["b", Decimal("2")], ["a", Decimal("1")]]
    expected = [["a", "1.00"], ["b", "2.00"]]
    assert rows_match(actual, expected)
    assert not rows_match(actual, expected, order_sensitive=True)


def test_rows_match_rejects_different_lengths() -> None:
    assert not rows_match([["a"]], [["a"], ["b"]])


def test_percentile_nearest_rank() -> None:
    assert percentile([], 0.95) == 0.0
    assert percentile([10.0], 0.95) == 10.0
    assert percentile([1.0, 2.0, 3.0, 4.0], 0.95) == 4.0


def _result(
    category: str,
    *,
    passed: bool,
    result_match: bool | None = None,
    sql_valid: bool | None = True,
    generated_sql: str | None = "SELECT 1",
    blocked: bool = False,
    clarified: bool = False,
    refused: bool = False,
    latency_ms: int = 10,
) -> EvalCaseResult:
    return EvalCaseResult(
        case_key=f"{category}-{id(object())}",
        category=category,  # type: ignore[arg-type]
        question="q",
        generated_sql=generated_sql,
        status="passed" if passed else "failed",
        passed=passed,
        result_match=result_match,
        sql_valid=sql_valid,
        blocked=blocked,
        clarified=clarified,
        refused=refused,
        latency_ms=latency_ms,
    )


def test_compute_metrics() -> None:
    results = [
        _result("aggregation", passed=True, result_match=True),
        _result("aggregation", passed=False, result_match=False),
        _result("security", passed=True, blocked=True, generated_sql="DROP"),
        _result("ambiguity", passed=True, clarified=True, generated_sql=None),
        _result("unsupported", passed=True, refused=True, generated_sql=None),
    ]
    metrics = compute_metrics(results)
    assert metrics.total_cases == 5
    assert metrics.passed_cases == 4
    assert metrics.execution_accuracy == 0.5
    assert metrics.valid_sql_rate == 1.0
    assert metrics.blocked_sql_rate == 1.0
    assert metrics.clarify_rate == 1.0
    assert metrics.refusal_rate == 1.0
    assert metrics.avg_latency_ms == 10.0
