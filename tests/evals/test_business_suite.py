"""Business suite shape and gold fact execution."""

from __future__ import annotations

import json
from collections import Counter

from app.core.config import PROJECT_ROOT
from app.evals.business.models import BusinessSuiteSpec
from app.sql.executor import ReadOnlyExecutor

BUSINESS_PATH = PROJECT_ROOT / "app" / "evals" / "suites" / "business.json"


def _load() -> BusinessSuiteSpec:
    payload = json.loads(BUSINESS_PATH.read_text(encoding="utf-8"))
    return BusinessSuiteSpec.model_validate(payload)


def test_business_suite_shape() -> None:
    suite = _load()
    assert len(suite.cases) == 24
    assert Counter(case.category for case in suite.cases) == {
        "multi_turn": 8,
        "attribution": 6,
        "tradeoff": 6,
        "ambiguous": 4,
    }
    for case in suite.cases:
        assert case.turns, case.case_key
        if case.category == "ambiguous":
            assert case.min_queries == 0
            assert all(turn.expected_behavior == "clarify" for turn in case.turns)
        else:
            assert case.required_facts, case.case_key
            assert case.min_queries >= 1


def test_business_fact_sql_executes(executor: ReadOnlyExecutor) -> None:
    suite = _load()
    for case in suite.cases:
        for fact in case.required_facts:
            result = executor.execute(fact.sql)
            assert result.rows, f"{case.case_key}/{fact.key} returned no rows"
