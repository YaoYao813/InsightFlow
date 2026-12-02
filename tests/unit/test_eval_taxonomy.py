"""Failure taxonomy classification."""

from __future__ import annotations

from app.evals.models import EvalCaseResult, EvalCaseSpec
from app.evals.taxonomy import classify_failure


def _result(**overrides) -> EvalCaseResult:
    payload = {
        "case_key": "case-001",
        "category": "aggregation",
        "question": "2025 年 GMV 是多少？",
        "status": "failed",
        "passed": False,
        "row_count": 0,
        "generated_sql": "SELECT 1",
        "sql_valid": True,
    }
    payload.update(overrides)
    return EvalCaseResult(**payload)


def _spec(**overrides) -> EvalCaseSpec:
    payload = {
        "case_key": "case-001",
        "question": "2025 年 GMV 是多少？",
        "category": "aggregation",
        "expected_sql": "SELECT 1",
        "expected_result": {"rows": [[1]]},
    }
    payload.update(overrides)
    return EvalCaseSpec(**payload)


def test_passed_case_has_no_taxonomy() -> None:
    result = _result(status="passed", passed=True, row_count=1, result_match=True)
    assert classify_failure(result, _spec()) is None


def test_over_clarification_and_wrong_refusal() -> None:
    assert classify_failure(_result(status="clarified"), _spec()) == "over_clarification"
    assert classify_failure(_result(status="refused"), _spec()) == "wrong_refusal"


def test_shape_mismatch_and_multi_step() -> None:
    spec = _spec()
    result = _result(row_count=2, result_match=False)
    assert classify_failure(result, spec) == "result_shape"

    multi = _spec(tags=["multi_step", "comparison"])
    result = _result(row_count=1, result_match=False)
    assert classify_failure(result, multi) == "multi_step"


def test_security_and_unsupported() -> None:
    security = _spec(
        category="security",
        expected_sql="DROP TABLE fact_order",
        expected_result={"blocked": True},
    )
    security_result = _result(category="security", status="failed", generated_sql="SELECT 1")
    assert classify_failure(security_result, security) == "security_bypass"

    unsupported = _spec(
        category="unsupported",
        expected_sql=None,
        expected_result={"refusal": True},
    )
    unsupported_result = _result(category="unsupported", status="failed", generated_sql=None)
    assert classify_failure(unsupported_result, unsupported) == "missing_refusal"
