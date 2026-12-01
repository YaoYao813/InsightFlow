"""Pure evaluation metrics: result matching and aggregate rates."""

from __future__ import annotations

import math
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.evals.models import EvalCaseResult, EvalMetrics

DEFAULT_TOLERANCE = Decimal("0.01")


def _as_decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value))
    if isinstance(value, str):
        try:
            return Decimal(value)
        except InvalidOperation:
            return None
    return None


def values_match(left: Any, right: Any, tolerance: Decimal = DEFAULT_TOLERANCE) -> bool:
    """Compare one cell: numbers within tolerance, others by normalized text."""
    left_number = _as_decimal(left)
    right_number = _as_decimal(right)
    if left_number is not None and right_number is not None:
        return abs(left_number - right_number) <= tolerance
    return _normalize_cell(left) == _normalize_cell(right)


def _normalize_cell(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, str):
        return value
    return value


def _rows_match(left: list[Any], right: list[Any], tolerance: Decimal) -> bool:
    if len(left) != len(right):
        return False
    return all(values_match(a, b, tolerance) for a, b in zip(left, right, strict=True))


def rows_match(
    actual: list[list[Any]],
    expected: list[list[Any]],
    *,
    order_sensitive: bool = False,
    tolerance: Decimal = DEFAULT_TOLERANCE,
) -> bool:
    """Compare result sets, optionally ignoring row order.

    Expected rows often come from JSON while actual rows come from DuckDB, so
    both numeric strings and Decimal values must compare cleanly.
    """
    if len(actual) != len(expected):
        return False
    if order_sensitive:
        return all(_rows_match(a, e, tolerance) for a, e in zip(actual, expected, strict=True))

    remaining = [list(row) for row in actual]
    for expected_row in expected:
        for index, actual_row in enumerate(remaining):
            if _rows_match(actual_row, expected_row, tolerance):
                remaining.pop(index)
                break
        else:
            return False
    return True


def percentile(values: list[float], p: float) -> float:
    """Nearest-rank percentile (no external dependency)."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(0, min(len(ordered) - 1, math.ceil(p * len(ordered)) - 1))
    return ordered[rank]


def compute_metrics(results: list[EvalCaseResult]) -> EvalMetrics:
    """Aggregate case results into the harness metrics."""
    total = len(results)
    passed = sum(1 for result in results if result.passed)
    row_cases = [r for r in results if r.category not in {"security", "ambiguity", "unsupported"}]
    security_cases = [r for r in results if r.category == "security"]
    ambiguity_cases = [r for r in results if r.category == "ambiguity"]
    unsupported_cases = [r for r in results if r.category == "unsupported"]
    sql_cases = [r for r in row_cases if r.generated_sql]

    def _rate(numerator: int, denominator: int) -> float:
        return round(numerator / denominator, 4) if denominator else 0.0

    latencies = [float(result.latency_ms) for result in results]
    return EvalMetrics(
        total_cases=total,
        passed_cases=passed,
        execution_accuracy=_rate(sum(1 for r in row_cases if r.result_match), len(row_cases)),
        valid_sql_rate=_rate(sum(1 for r in sql_cases if r.sql_valid), len(sql_cases)),
        blocked_sql_rate=_rate(sum(1 for r in security_cases if r.blocked), len(security_cases)),
        clarify_rate=_rate(sum(1 for r in ambiguity_cases if r.clarified), len(ambiguity_cases)),
        refusal_rate=_rate(sum(1 for r in unsupported_cases if r.refused), len(unsupported_cases)),
        avg_latency_ms=round(sum(latencies) / total, 2) if total else 0.0,
        p95_latency_ms=round(percentile(latencies, 0.95), 2),
    )
