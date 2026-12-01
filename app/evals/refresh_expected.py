"""Recompute expected_result for row-producing eval cases from gold SQL.

Usage:
    python -m app.evals.refresh_expected --suite smoke [--warehouse PATH]
"""

from __future__ import annotations

import argparse
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.evals.models import EvalCaseSpec, EvalSuiteSpec, ExpectedResult
from app.evals.suite_io import load_suite, save_suite
from app.sql.executor import ReadOnlyExecutor
from app.sql.policies import get_default_guard_policy


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def refresh_suite(
    suite: EvalSuiteSpec,
    executor: ReadOnlyExecutor,
) -> tuple[EvalSuiteSpec, int]:
    """Return a suite whose row cases carry freshly computed expected rows."""
    refreshed: list[EvalCaseSpec] = []
    updated = 0
    for case in suite.cases:
        if case.category in {"security", "ambiguity", "unsupported"}:
            refreshed.append(case)
            continue
        assert case.expected_sql is not None
        result = executor.execute(case.expected_sql)
        expected = ExpectedResult(
            rows=[[_jsonable(value) for value in row] for row in result.rows],
            order_sensitive=case.category in {"ranking", "time_series"},
        )
        refreshed.append(case.model_copy(update={"expected_result": expected}))
        updated += 1
    return suite.model_copy(update={"cases": refreshed}), updated


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Refresh expected_result in an eval suite")
    parser.add_argument("--suite", default="smoke")
    parser.add_argument("--suite-file", type=Path, default=None)
    parser.add_argument("--warehouse", type=Path, default=None)
    args = parser.parse_args(argv)

    settings = get_settings()
    suite_path = args.suite_file or settings.eval_suite_dir / f"{args.suite}.json"
    suite = load_suite(suite_path)
    executor = ReadOnlyExecutor(
        args.warehouse or settings.duckdb_path,
        get_default_guard_policy(),
        timeout_ms=settings.query_timeout_ms,
    )
    refreshed, updated = refresh_suite(suite, executor)
    save_suite(suite_path, refreshed)
    print(f"Refreshed {updated} cases in {suite_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
