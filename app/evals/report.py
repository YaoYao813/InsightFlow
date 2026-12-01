"""Persist evaluation reports as JSON and Markdown."""

from __future__ import annotations

import json
from pathlib import Path

from app.evals.models import EvalReport


def render_markdown(report: EvalReport) -> str:
    """Human-readable summary for README/regression notes."""
    metrics = report.metrics
    lines = [
        f"# Eval report — {report.suite} ({report.version})",
        "",
        f"- generated_at: {report.generated_at.isoformat()}",
        f"- generator: {report.generator}",
        f"- passed: {metrics.passed_cases}/{metrics.total_cases}",
        f"- execution_accuracy: {metrics.execution_accuracy}",
        f"- valid_sql_rate: {metrics.valid_sql_rate}",
        f"- blocked_sql_rate: {metrics.blocked_sql_rate}",
        f"- clarify_rate: {metrics.clarify_rate}",
        f"- refusal_rate: {metrics.refusal_rate}",
        f"- avg_latency_ms: {metrics.avg_latency_ms}",
        f"- p95_latency_ms: {metrics.p95_latency_ms}",
        "",
        "| case | category | status | failure | latency_ms |",
        "|---|---|---|---|---|",
    ]
    for case in report.cases:
        lines.append(
            f"| {case.case_key} | {case.category} | {case.status} | "
            f"{case.failure_category or ''} | {case.latency_ms} |"
        )
    if report.notes:
        lines.extend(["", "## Notes", ""])
        lines.extend(f"- {note}" for note in report.notes)
    return "\n".join(lines) + "\n"


def write_report(report: EvalReport, report_dir: Path | str) -> tuple[Path, Path]:
    """Write JSON + Markdown report files and return their paths."""
    directory = Path(report_dir)
    directory.mkdir(parents=True, exist_ok=True)
    stamp = report.generated_at.strftime("%Y%m%dT%H%M%SZ")
    json_path = directory / f"{report.suite}-{stamp}.json"
    md_path = directory / f"{report.suite}-{stamp}.md"
    json_path.write_text(
        json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, md_path
