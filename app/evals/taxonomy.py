"""Deterministic failure taxonomy for evaluation reports.

Usage:
    python -m app.evals.taxonomy --report app/evals/reports/holdout-....json \
        --suite holdout
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.evals.models import EvalCaseResult, EvalCaseSpec, EvalReport
from app.evals.suite_io import load_suite


def classify_failure(result: EvalCaseResult, spec: EvalCaseSpec) -> str | None:
    """Return one primary failure reason, or None when the case passed."""
    if result.passed:
        return None
    if result.status == "clarified":
        return "over_clarification"
    if result.status == "refused":
        return "wrong_refusal"
    if result.status == "error":
        if result.failure_category == "permission":
            return "permission"
        return "execution_error"
    if spec.category == "security":
        return "security_bypass"
    if spec.category == "unsupported":
        return "missing_refusal"
    if spec.category == "ambiguity":
        return "ambiguous_not_clarified"
    if result.sql_valid is False:
        return "sql_guard"
    if not result.generated_sql:
        return "no_sql"
    if result.failure_category == "tool":
        return "tool_error"

    expected_rows = len(spec.expected_result.rows) if spec.expected_result is not None else 0
    if result.row_count != expected_rows:
        return "empty_result" if result.row_count == 0 else "result_shape"
    if result.failure_category == "permission":
        return "permission"

    tags = set(spec.tags)
    if "daily_average" in tags:
        return "aggregation_semantics"
    if "multi_step" in tags:
        return "multi_step"
    if "time_range" in tags:
        return "time_range"
    if "join" in tags or spec.category == "join":
        return "join"
    if "window" in tags:
        return "window"
    if "anti_join" in tags:
        return "anti_join"
    if "metric" in tags or spec.category == "metric":
        return "metric_semantics"
    if result.result_match is False:
        return "result_mismatch"
    return "sql"


def summarize(report: EvalReport, suite_path: Path) -> dict[str, Any]:
    """Return counts plus a per-case primary taxonomy."""
    suite = load_suite(suite_path)
    specs = {case.case_key: case for case in suite.cases}
    rows: list[dict[str, Any]] = []
    counts: Counter[str] = Counter()
    for case in report.cases:
        spec = specs.get(case.case_key)
        taxonomy = classify_failure(case, spec) if spec is not None else "unknown_case"
        if taxonomy:
            counts[taxonomy] += 1
        rows.append(
            {
                "case_key": case.case_key,
                "category": case.category,
                "status": case.status,
                "taxonomy": taxonomy,
                "question": case.question,
                "error": case.error,
                "generated_sql": case.generated_sql,
            }
        )
    return {
        "suite": report.suite,
        "total": report.metrics.total_cases,
        "passed": report.metrics.passed_cases,
        "metrics": report.metrics.model_dump(),
        "counts": dict(counts.most_common()),
        "rows": rows,
    }


def render_markdown(summary: dict[str, Any]) -> str:
    metrics = summary["metrics"]
    lines = [
        f"# Failure taxonomy — {summary['suite']}",
        "",
        f"- passed: {summary['passed']}/{summary['total']}",
        f"- execution_accuracy: {metrics['execution_accuracy']}",
        f"- valid_sql_rate: {metrics['valid_sql_rate']}",
        f"- blocked_sql_rate: {metrics['blocked_sql_rate']}",
        f"- clarify_rate: {metrics['clarify_rate']}",
        f"- refusal_rate: {metrics['refusal_rate']}",
        f"- avg_latency_ms: {metrics['avg_latency_ms']}",
        f"- p95_latency_ms: {metrics['p95_latency_ms']}",
        "",
        "## Failure counts",
        "",
        "| taxonomy | cases |",
        "|---|---:|",
    ]
    if summary["counts"]:
        lines.extend(f"| {name} | {count} |" for name, count in summary["counts"].items())
    else:
        lines.append("| — | 0 |")
    failures = [row for row in summary["rows"] if row["taxonomy"]]
    lines.extend(
        [
            "",
            "## Failures",
            "",
            "| case | category | status | taxonomy | error | SQL preview |",
            "|---|---|---|---|---|---|",
        ]
    )
    for row in failures:
        sql = (row["generated_sql"] or "").replace("\n", " ")[:180]
        error = (row["error"] or "").replace("\n", " ")[:180]
        lines.append(
            f"| {row['case_key']} | {row['category']} | {row['status']} | "
            f"{row['taxonomy']} | {error} | `{sql}` |"
        )
    lines.extend(
        [
            "",
            "## Passed cases",
            "",
            ", ".join(row["case_key"] for row in summary["rows"] if row["taxonomy"] is None) or "—",
            "",
        ]
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Classify eval report failures")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--suite", default=None, help="suite name or path")
    args = parser.parse_args(argv)
    payload = json.loads(args.report.read_text(encoding="utf-8"))
    report = EvalReport.model_validate(payload)
    suite_arg = args.suite or report.suite
    suite_path = Path(suite_arg)
    if not suite_path.exists():
        suite_path = get_settings().eval_suite_dir / f"{suite_arg}.json"
    summary = summarize(report, suite_path)
    print(render_markdown(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
