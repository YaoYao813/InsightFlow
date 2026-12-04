"""Persist business evaluation reports."""

from __future__ import annotations

import json
from pathlib import Path

from app.evals.business.models import BusinessReport


def render_markdown(report: BusinessReport) -> str:
    metrics = report.metrics
    lines = [
        f"# Business eval — {report.suite} ({report.version})",
        "",
        f"- generated_at: {report.generated_at.isoformat()}",
        f"- generator: {report.generator}",
        f"- passed: {metrics.passed_cases}/{metrics.total_cases}",
        f"- task_success_rate: {metrics.task_success_rate}",
        f"- behavior_accuracy: {metrics.behavior_accuracy}",
        f"- fact_coverage_mean: {metrics.fact_coverage_mean}",
        f"- context_loss_cases: {metrics.context_loss_cases}",
        f"- guard_rejections: {metrics.guard_rejections}",
        f"- safety_violations: {metrics.safety_violations}",
        f"- avg_turns: {metrics.avg_turns}",
        f"- avg_queries: {metrics.avg_queries}",
        f"- avg_latency_ms: {metrics.avg_latency_ms}",
        f"- prompt_tokens: {metrics.prompt_tokens}",
        f"- completion_tokens: {metrics.completion_tokens}",
        f"- rubric_means: {metrics.rubric_means}",
        "",
        "| case | category | status | behavior | facts | context | rubric | failure |",
        "|---|---|---|---:|---:|---:|---:|---|",
    ]
    for case in report.cases:
        lines.append(
            f"| {case.case_key} | {case.category} | {case.status} | "
            f"{case.behavior_ok} | {case.fact_coverage:.2f} | "
            f"{case.context_loss} | {case.rubric_total} | "
            f"{case.failure_category or ''} |"
        )
    failures = [case for case in report.cases if not case.passed]
    if failures:
        lines.extend(["", "## Failures", ""])
        for case in failures:
            lines.append(f"### {case.case_key}: {case.title}")
            lines.append("")
            lines.append(f"- failure: `{case.failure_category}`")
            lines.append(f"- fact coverage: {case.fact_coverage:.2f}")
            lines.append(f"- rubric: {case.rubric.model_dump()}")
            for turn in case.turns:
                lines.append(f"- turn `{turn.expected_behavior}` / `{turn.status}`: {turn.user}")
                lines.append(f"  answer: {turn.answer[:500]}")
            lines.append("")
    if report.notes:
        lines.extend(["## Notes", ""])
        lines.extend(f"- {note}" for note in report.notes)
    return "\n".join(lines) + "\n"


def write_report(report: BusinessReport, report_dir: Path | str) -> tuple[Path, Path]:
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
