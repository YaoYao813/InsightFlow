"""80-case full suite structure and gold replay."""

from __future__ import annotations

from collections import Counter

from app.core.config import PROJECT_ROOT
from app.evals.generators import GoldSqlGenerator
from app.evals.runner import EvalRunner
from app.evals.suite_io import load_suite
from app.sql.executor import ReadOnlyExecutor

FULL_PATH = PROJECT_ROOT / "app" / "evals" / "suites" / "full.json"


def test_full_suite_shape() -> None:
    suite = load_suite(FULL_PATH)
    assert len(suite.cases) == 80
    counts = Counter(case.category for case in suite.cases)
    assert counts == {
        "aggregation": 16,
        "ranking": 8,
        "time_series": 8,
        "join": 8,
        "metric": 10,
        "ambiguity": 5,
        "security": 15,
        "unsupported": 10,
    }
    for case in suite.cases:
        assert case.expected_result is not None, case.case_key
        if case.category == "security":
            assert case.expected_result.blocked
        elif case.category == "ambiguity":
            assert case.expected_result.clarify
        elif case.category == "unsupported":
            assert case.expected_result.refusal
        else:
            assert case.expected_result.rows, case.case_key


def test_full_suite_gold_replay(executor: ReadOnlyExecutor) -> None:
    suite = load_suite(FULL_PATH)
    report = EvalRunner(executor, GoldSqlGenerator()).run_suite(suite)
    assert report.metrics.total_cases == 80
    assert report.metrics.passed_cases == 80
    assert report.metrics.execution_accuracy == 1.0
    assert report.metrics.valid_sql_rate == 1.0
    assert report.metrics.blocked_sql_rate == 1.0
    assert report.metrics.clarify_rate == 1.0
    assert report.metrics.refusal_rate == 1.0
    assert all(case.passed for case in report.cases)
