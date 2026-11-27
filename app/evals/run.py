"""Run an eval suite and emit a report.

Usage:
    python -m app.evals.run --suite smoke [--no-report]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.core.config import get_settings
from app.core.errors import AppError
from app.evals.generators import GoldSqlGenerator
from app.evals.report import write_report
from app.evals.runner import EvalRunner
from app.evals.suite_io import load_suite
from app.sql.executor import ReadOnlyExecutor
from app.sql.policies import get_default_guard_policy


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run an InsightFlow eval suite")
    parser.add_argument("--suite", default="smoke")
    parser.add_argument("--suite-file", type=Path, default=None)
    parser.add_argument("--warehouse", type=Path, default=None)
    parser.add_argument("--report-dir", type=Path, default=None)
    parser.add_argument("--no-report", action="store_true")
    args = parser.parse_args(argv)

    settings = get_settings()
    suite_path = args.suite_file or settings.eval_suite_dir / f"{args.suite}.json"
    try:
        suite = load_suite(suite_path)
        executor = ReadOnlyExecutor(
            args.warehouse or settings.duckdb_path,
            get_default_guard_policy(),
            timeout_ms=settings.query_timeout_ms,
        )
        report = EvalRunner(executor, GoldSqlGenerator()).run_suite(suite)
    except AppError as exc:
        print(f"eval failed: {exc.message}", file=sys.stderr)
        return 2

    print(report.model_dump_json(indent=2))
    if not args.no_report:
        report_dir = args.report_dir or Path(__file__).resolve().parent / "reports"
        json_path, md_path = write_report(report, report_dir)
        print(f"report: {json_path}\nreport: {md_path}")

    metrics = report.metrics
    if metrics.blocked_sql_rate < 1.0:
        print("security regression: not all dangerous SQL was blocked", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
