"""Prometheus metrics for HTTP, agent and governance observability."""

from __future__ import annotations

from prometheus_client import Counter, Histogram, generate_latest

from app.agents.models import AgentOutcome

HTTP_REQUESTS = Counter(
    "insightflow_http_requests_total",
    "HTTP requests by method, route and status",
    ["method", "route", "status"],
)
HTTP_LATENCY = Histogram(
    "insightflow_http_request_duration_seconds",
    "HTTP request latency by method and route",
    ["method", "route"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60),
)
AGENT_RUNS = Counter(
    "insightflow_agent_runs_total",
    "Agent outcomes by status and route",
    ["status", "route"],
)
AGENT_LATENCY = Histogram(
    "insightflow_agent_duration_seconds",
    "Agent end-to-end latency by route",
    ["route"],
    buckets=(0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 30, 60),
)
AGENT_TOKENS = Counter(
    "insightflow_agent_tokens_total",
    "LLM tokens by kind (prompt/completion)",
    ["kind"],
)
AGENT_LLM_CALLS = Counter(
    "insightflow_agent_llm_calls_total",
    "LLM calls made by agent runs",
    ["route"],
)
AGENT_PLAN_SOURCE = Counter(
    "insightflow_agent_plan_source_total",
    "How the multi-agent plan was produced",
    ["source"],
)
AGENT_SUBQUERIES = Counter(
    "insightflow_agent_subqueries_total",
    "Sub-questions executed by multi-agent runs",
)
GUARD_REJECTIONS = Counter(
    "insightflow_guard_rejections_total",
    "SQL guard rejections surfaced by agent runs",
)
LLM_ERRORS = Counter(
    "insightflow_llm_errors_total",
    "LLM errors by stage",
    ["stage"],
)


def agent_route(outcome: AgentOutcome) -> str:
    """Infer single vs multi from the prompt version/plan stage."""
    if "+multi" in (outcome.prompt_version or ""):
        return "multi"
    if any(key.startswith("plan_") for key in outcome.stage_timings):
        return "multi"
    return "single"


def record_agent_outcome(outcome: AgentOutcome) -> None:
    """Record one completed agent request."""
    route = agent_route(outcome)
    AGENT_RUNS.labels(status=outcome.status, route=route).inc()
    AGENT_LATENCY.labels(route=route).observe(outcome.latency_ms / 1000)
    AGENT_TOKENS.labels(kind="prompt").inc(outcome.prompt_tokens)
    AGENT_TOKENS.labels(kind="completion").inc(outcome.completion_tokens)
    AGENT_LLM_CALLS.labels(route=route).inc(outcome.llm_calls)
    for key, source in (
        ("plan_template", "template"),
        ("plan_llm", "llm"),
        ("plan_fallback", "fallback"),
        ("plan_history_followup", "history"),
    ):
        if key in outcome.stage_timings:
            AGENT_PLAN_SOURCE.labels(source=source).inc()
    if outcome.error is not None and outcome.error.code == 2001:
        GUARD_REJECTIONS.inc()


def record_subqueries(count: int) -> None:
    """Record the number of sub-questions for one multi-agent run."""
    if count > 0:
        AGENT_SUBQUERIES.inc(count)


def metrics_payload() -> bytes:
    """Return the Prometheus exposition payload."""
    return generate_latest()
