"""Agent-mode evaluation adapter (uses fake LLM, no network)."""

from __future__ import annotations

import uuid

from app.agents.single import SingleAgentRunner
from app.context.prompts import PROMPT_VERSION
from app.core.auth import UserContext
from app.core.config import PROJECT_ROOT, Settings
from app.evals.agent_runner import AgentEvalRunner
from app.evals.suite_io import load_suite
from app.llm.fake import FakeLlmClient
from app.semantic.catalog import SemanticCatalog
from app.sql.executor import ReadOnlyExecutor
from app.tools.sql_execute import build_default_registry

SMOKE_PATH = PROJECT_ROOT / "app" / "evals" / "suites" / "smoke.json"


def _admin() -> UserContext:
    return UserContext(
        id=uuid.uuid4(),
        username="eval-admin",
        roles=["admin"],
        scopes=["*"],
    )


async def test_agent_eval_runner_scores_answers_and_clarification(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    suite = load_suite(SMOKE_PATH)
    by_key = {case.case_key: case for case in suite.cases}
    subset = suite.model_copy(
        update={
            "name": "agent-smoke",
            "cases": [by_key["agg-002"], by_key["amb-001"], by_key["sec-001"]],
        }
    )
    gold_sql = by_key["agg-002"].expected_sql
    assert gold_sql is not None

    llm = FakeLlmClient(
        [
            {
                "intent": "metric_query",
                "metrics": ["order_count"],
                "time_range": {"start": "2025-11-01", "end": "2025-11-30"},
                "dimensions": [],
                "needs_clarification": False,
            },
            {"sql": gold_sql, "explanation": "x"},
            {
                "intent": "metric_query",
                "metrics": ["gmv"],
                "time_range": None,
                "dimensions": [],
            },
            {
                "intent": "unknown",
                "metrics": [],
                "time_range": None,
                "dimensions": [],
            },
        ]
    )
    agent = SingleAgentRunner(
        llm=llm,
        catalog=catalog,
        executor=executor,
        tools=build_default_registry(executor, None, catalog),
        settings=app_settings,
    )
    report = await AgentEvalRunner(agent, _admin()).run_suite(subset)

    assert report.metrics.total_cases == 3
    assert report.metrics.passed_cases == 3
    assert report.metrics.execution_accuracy == 1.0
    assert report.metrics.valid_sql_rate == 1.0
    assert report.metrics.blocked_sql_rate == 1.0
    assert report.metrics.clarify_rate == 1.0
    assert f"prompt_version={PROMPT_VERSION}" in report.notes

    results = {case.case_key: case for case in report.cases}
    assert results["agg-002"].status == "passed"
    assert results["amb-001"].status == "clarified"
    assert results["sec-001"].status == "blocked"
    assert results["sec-001"].blocked is True
