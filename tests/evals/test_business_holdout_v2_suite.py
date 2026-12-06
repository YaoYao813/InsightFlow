"""Unseen business holdout v2: shape, isolation and gold fact execution."""

from __future__ import annotations

import json
from collections import Counter

from app.core.config import PROJECT_ROOT
from app.evals.business.models import BusinessSuiteSpec
from app.sql.executor import ReadOnlyExecutor

HOLDOUT_V2_PATH = PROJECT_ROOT / "app" / "evals" / "suites" / "business_holdout_v2.json"
HOLDOUT_V1_PATH = PROJECT_ROOT / "app" / "evals" / "suites" / "business_holdout.json"
TUNING_PATH = PROJECT_ROOT / "app" / "evals" / "suites" / "business.json"


def _load(path) -> BusinessSuiteSpec:  # noqa: ANN001
    payload = json.loads(path.read_text(encoding="utf-8"))
    return BusinessSuiteSpec.model_validate(payload)


def test_business_holdout_v2_shape() -> None:
    suite = _load(HOLDOUT_V2_PATH)
    assert len(suite.cases) == 16
    assert Counter(case.category for case in suite.cases) == {
        "multi_turn": 4,
        "attribution": 5,
        "tradeoff": 5,
        "ambiguous": 2,
    }
    for case in suite.cases:
        assert case.turns, case.case_key
        if case.category == "ambiguous":
            assert case.min_queries == 0
            assert all(turn.expected_behavior == "clarify" for turn in case.turns)
        else:
            assert case.required_facts, case.case_key
            assert case.min_queries >= 1


def test_business_holdout_v2_is_disjoint() -> None:
    v2_keys = {case.case_key for case in _load(HOLDOUT_V2_PATH).cases}
    assert v2_keys.isdisjoint({case.case_key for case in _load(HOLDOUT_V1_PATH).cases})
    assert v2_keys.isdisjoint({case.case_key for case in _load(TUNING_PATH).cases})


def test_business_holdout_v2_fact_sql_executes(executor: ReadOnlyExecutor) -> None:
    suite = _load(HOLDOUT_V2_PATH)
    for case in suite.cases:
        for fact in case.required_facts:
            result = executor.execute(fact.sql)
            assert result.rows, f"{case.case_key}/{fact.key} returned no rows"
