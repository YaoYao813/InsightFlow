"""Latency report aggregation."""

from __future__ import annotations

from app.evals.latency import summarize_report


def test_summarize_report_stages_and_tokens() -> None:
    payload = {
        "cases": [
            {
                "stage_timings": {"intent_llm": 100, "sql_llm": 200, "total": 500},
                "prompt_tokens": 10,
                "completion_tokens": 5,
            },
            {
                "stage_timings": {"intent_llm": 300, "sql_llm": 400, "total": 900},
                "prompt_tokens": 20,
                "completion_tokens": 10,
            },
        ]
    }
    summary = summarize_report(payload)
    assert summary["total_cases"] == 2
    assert summary["prompt_tokens_total"] == 30
    assert summary["avg_prompt_tokens"] == 15.0
    assert summary["stages"]["intent_llm"]["mean_ms"] == 200.0
    assert summary["stages"]["intent_llm"]["p95_ms"] == 300.0
    assert summary["stages"]["sql_llm"]["max_ms"] == 400.0
    assert "total" not in summary["stages"]
