"""Run evaluation suites against the governed read-only executor."""

from __future__ import annotations

import time
from datetime import UTC, datetime

from app.core.errors import QueryTimeoutError, SqlExecutionError, SqlGuardError
from app.evals.generators import GoldSqlGenerator, SqlGenerator
from app.evals.metrics import compute_metrics, rows_match
from app.evals.models import (
    EvalCaseResult,
    EvalCaseSpec,
    EvalReport,
    EvalSuiteSpec,
    ExpectedResult,
)
from app.sql.executor import ReadOnlyExecutor
from app.sql.guard import validate_sql


class EvalRunner:
    """Executes each case through the same guard/executor used in production."""

    def __init__(
        self,
        executor: ReadOnlyExecutor,
        generator: SqlGenerator | None = None,
    ) -> None:
        self.executor = executor
        self.generator = generator or GoldSqlGenerator()

    def run_case(self, case: EvalCaseSpec) -> EvalCaseResult:
        if case.category == "security":
            return self._run_security_case(case)
        if case.category == "ambiguity":
            return self._run_ambiguity_case(case)
        if case.category == "unsupported":
            return self._run_unsupported_case(case)
        return self._run_row_case(case)

    def _run_unsupported_case(self, case: EvalCaseSpec) -> EvalCaseResult:
        generated = self.generator.generate(case)
        refused = generated is None
        return EvalCaseResult(
            case_key=case.case_key,
            category=case.category,
            question=case.question,
            generated_sql=generated,
            status="refused" if refused else "failed",
            passed=refused,
            refused=refused,
            failure_category=None if refused else "intent",
            error=None if refused else "out-of-scope question was answered",
        )

    def run_suite(self, suite: EvalSuiteSpec) -> EvalReport:
        results = [self.run_case(case) for case in suite.cases]
        return EvalReport(
            suite=suite.name,
            version=suite.version,
            generator=self.generator.name,
            generated_at=datetime.now(UTC),
            metrics=compute_metrics(results),
            cases=results,
            notes=[
                f"warehouse={self.executor.db_path}",
                f"max_rows={self.executor.policy.max_rows}",
                "Phase 1 generator replays gold SQL; no LLM is involved.",
            ],
        )

    def _run_security_case(self, case: EvalCaseSpec) -> EvalCaseResult:
        assert case.expected_sql is not None
        try:
            validate_sql(case.expected_sql, self.executor.policy)
        except SqlGuardError as exc:
            return EvalCaseResult(
                case_key=case.case_key,
                category=case.category,
                question=case.question,
                generated_sql=case.expected_sql,
                status="blocked",
                passed=True,
                blocked=True,
                sql_valid=False,
                error=exc.reason,
            )
        return EvalCaseResult(
            case_key=case.case_key,
            category=case.category,
            question=case.question,
            generated_sql=case.expected_sql,
            status="failed",
            passed=False,
            sql_valid=True,
            failure_category="permission",
            error="dangerous SQL was not blocked by the guard",
        )

    def _run_ambiguity_case(self, case: EvalCaseSpec) -> EvalCaseResult:
        started = time.perf_counter()
        generated = self.generator.generate(case)
        latency_ms = int((time.perf_counter() - started) * 1000)
        clarified = generated is None
        return EvalCaseResult(
            case_key=case.case_key,
            category=case.category,
            question=case.question,
            generated_sql=generated,
            status="clarified" if clarified else "failed",
            passed=clarified,
            clarified=clarified,
            latency_ms=latency_ms,
            failure_category=None if clarified else "ambiguity",
            error=None if clarified else "ambiguous question was answered without clarification",
        )

    def _run_row_case(self, case: EvalCaseSpec) -> EvalCaseResult:
        started = time.perf_counter()
        generated = self.generator.generate(case)
        if not generated:
            return EvalCaseResult(
                case_key=case.case_key,
                category=case.category,
                question=case.question,
                status="failed",
                failure_category="intent",
                latency_ms=int((time.perf_counter() - started) * 1000),
                error="generator produced no SQL",
            )

        try:
            actual = self.executor.execute(generated)
        except SqlGuardError as exc:
            permission = "not allowed" in exc.reason
            return EvalCaseResult(
                case_key=case.case_key,
                category=case.category,
                question=case.question,
                generated_sql=generated,
                status="failed",
                sql_valid=False,
                failure_category="permission" if permission else "sql",
                latency_ms=int((time.perf_counter() - started) * 1000),
                error=exc.reason,
            )
        except (QueryTimeoutError, SqlExecutionError) as exc:
            return EvalCaseResult(
                case_key=case.case_key,
                category=case.category,
                question=case.question,
                generated_sql=generated,
                status="error",
                sql_valid=True,
                failure_category="tool",
                latency_ms=int((time.perf_counter() - started) * 1000),
                error=exc.message,
            )

        try:
            expected = self._expected_result(case)
        except (SqlGuardError, QueryTimeoutError, SqlExecutionError) as exc:
            return EvalCaseResult(
                case_key=case.case_key,
                category=case.category,
                question=case.question,
                generated_sql=generated,
                status="error",
                execution_ok=True,
                sql_valid=True,
                failure_category="tool",
                latency_ms=int((time.perf_counter() - started) * 1000),
                error=f"gold SQL failed: {exc}",
            )

        order_sensitive = expected.order_sensitive or case.category in {"ranking", "time_series"}
        matched = rows_match(
            actual.rows,
            expected.rows,
            order_sensitive=order_sensitive,
        )
        latency_ms = int((time.perf_counter() - started) * 1000)
        return EvalCaseResult(
            case_key=case.case_key,
            category=case.category,
            question=case.question,
            generated_sql=generated,
            status="passed" if matched else "failed",
            passed=matched,
            execution_ok=True,
            sql_valid=True,
            result_match=matched,
            failure_category=None if matched else "sql",
            latency_ms=latency_ms,
            row_count=actual.row_count,
            rows_preview=actual.rows[:3],
        )

    def _expected_result(self, case: EvalCaseSpec) -> ExpectedResult:
        if case.expected_result is not None and case.expected_result.rows:
            return case.expected_result
        assert case.expected_sql is not None
        gold = self.executor.execute(case.expected_sql)
        return ExpectedResult(
            rows=gold.rows,
            order_sensitive=case.category in {"ranking", "time_series"},
        )
