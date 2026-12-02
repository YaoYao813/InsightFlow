"""Holdout and hard suites: shape and gold replay."""

from __future__ import annotations

from collections import Counter

import pytest

from app.core.config import PROJECT_ROOT
from app.evals.generators import GoldSqlGenerator
from app.evals.runner import EvalRunner
from app.evals.suite_io import load_suite
from app.sql.executor import ReadOnlyExecutor

CASES = {
    "holdout": (
        PROJECT_ROOT / "app" / "evals" / "suites" / "holdout.json",
        30,
        {
            "aggregation": 7,
            "ranking": 4,
            "time_series": 4,
            "join": 4,
            "metric": 4,
            "ambiguity": 2,
            "security": 2,
            "unsupported": 3,
        },
    ),
    "hard": (
        PROJECT_ROOT / "app" / "evals" / "suites" / "hard.json",
        20,
        {
            "aggregation": 8,
            "join": 4,
            "metric": 4,
            "ranking": 1,
            "time_series": 1,
            "security": 1,
            "ambiguity": 1,
        },
    ),
}


@pytest.mark.parametrize("name", CASES)
def test_suite_shape(name: str) -> None:
    path, expected_count, expected_categories = CASES[name]
    suite = load_suite(path)
    assert len(suite.cases) == expected_count
    assert Counter(case.category for case in suite.cases) == expected_categories
    assert all(case.expected_result is not None for case in suite.cases)


@pytest.mark.parametrize("name", CASES)
def test_gold_replay(name: str, executor: ReadOnlyExecutor) -> None:
    path, expected_count, _ = CASES[name]
    suite = load_suite(path)
    report = EvalRunner(executor, GoldSqlGenerator()).run_suite(suite)
    assert report.metrics.total_cases == expected_count
    assert report.metrics.passed_cases == expected_count
    assert all(case.passed for case in report.cases)
