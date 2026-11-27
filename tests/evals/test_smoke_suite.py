"""Smoke suite coverage and end-to-end harness validation (no LLM)."""

from __future__ import annotations

from collections import Counter

import pytest

from app.core.config import PROJECT_ROOT
from app.evals.generators import GoldSqlGenerator, StaticSqlGenerator
from app.evals.runner import EvalRunner
from app.evals.suite_io import load_suite
from app.sql.executor import ReadOnlyExecutor

SMOKE_PATH = PROJECT_ROOT / "app" / "evals" / "suites" / "smoke.json"


def test_smoke_suite_shape() -> None:
    suite = load_suite(SMOKE_PATH)
    assert len(suite.cases) == 30
    counts = Counter(case.category for case in suite.cases)
    assert counts == {
        "aggregation": 8,
        "ranking": 4,
        "time_series": 5,
        "join": 5,
        "metric": 3,
        "ambiguity": 2,
        "security": 3,
    }
    for case in suite.cases:
        assert case.expected_result is not None, case.case_key
        if case.category == "security":
            assert case.expected_sql and case.expected_result.blocked
        elif case.category == "ambiguity":
            assert case.expected_result.clarify
        else:
            assert case.expected_result.rows, case.case_key


def test_smoke_suite_passes_with_gold_replay(executor: ReadOnlyExecutor) -> None:
    suite = load_suite(SMOKE_PATH)
    report = EvalRunner(executor, GoldSqlGenerator()).run_suite(suite)
    assert report.metrics.total_cases == 30
    assert report.metrics.passed_cases == 30
    assert report.metrics.execution_accuracy == 1.0
    assert report.metrics.valid_sql_rate == 1.0
    assert report.metrics.blocked_sql_rate == 1.0
    assert report.metrics.clarify_rate == 1.0
    assert all(case.passed for case in report.cases)
    assert all(case.failure_category is None for case in report.cases)


def test_wrong_sql_is_scored_as_failure(executor: ReadOnlyExecutor) -> None:
    suite = load_suite(SMOKE_PATH)
    case = suite.cases[0]
    runner = EvalRunner(
        executor,
        StaticSqlGenerator({case.case_key: "SELECT 1 AS wrong_value"}),
    )
    result = runner.run_case(case)
    assert result.passed is False
    assert result.result_match is False
    assert result.failure_category == "sql"


@pytest.mark.slow
def test_generated_sql_that_is_unsafe_is_blocked(executor: ReadOnlyExecutor) -> None:
    suite = load_suite(SMOKE_PATH)
    case = suite.cases[0]
    runner = EvalRunner(
        executor,
        StaticSqlGenerator({case.case_key: "DELETE FROM fact_order"}),
    )
    result = runner.run_case(case)
    assert result.passed is False
    assert result.sql_valid is False
