"""Summarize per-stage latency and token usage from an agent eval report.

Usage:
    python -m app.evals.latency --report app/evals/reports/<smoke>.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from app.evals.metrics import percentile


def summarize_report(payload: dict[str, Any]) -> dict[str, Any]:
    cases = payload.get("cases") or []
    stage_values: dict[str, list[float]] = {}
    prompt_tokens = 0
    completion_tokens = 0
    for case in cases:
        for stage, value in (case.get("stage_timings") or {}).items():
            stage_values.setdefault(stage, []).append(float(value))
        prompt_tokens += int(case.get("prompt_tokens") or 0)
        completion_tokens += int(case.get("completion_tokens") or 0)
    stages = {
        stage: {
            "mean_ms": round(sum(values) / len(values), 1),
            "p95_ms": round(percentile(values, 0.95), 1),
            "max_ms": round(max(values), 1),
            "n": len(values),
        }
        for stage, values in sorted(stage_values.items())
        if stage != "total"
    }
    return {
        "total_cases": len(cases),
        "prompt_tokens_total": prompt_tokens,
        "completion_tokens_total": completion_tokens,
        "avg_prompt_tokens": round(prompt_tokens / len(cases), 1) if cases else 0.0,
        "stages": stages,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Summarize eval latency")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args(argv)
    if not args.report.exists():
        print(f"report not found: {args.report}", file=sys.stderr)
        return 2
    payload = json.loads(args.report.read_text(encoding="utf-8"))
    print(json.dumps(summarize_report(payload), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
