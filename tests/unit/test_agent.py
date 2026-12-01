"""Single-agent graph: success, clarification, repair and fail-closed paths."""

from __future__ import annotations

import uuid

from app.agents.models import AgentEvent
from app.agents.single import SingleAgentRunner
from app.core.auth import UserContext
from app.core.config import Settings
from app.llm.fake import DisabledLlmClient, FakeLlmClient
from app.semantic.catalog import SemanticCatalog
from app.sql.executor import ReadOnlyExecutor
from app.tools.sql_execute import build_default_registry

QUESTION = "2025 年 11 月支付订单数是多少？"
INTENT = {
    "intent": "metric_query",
    "metrics": ["order_count"],
    "time_range": {"start": "2025-11-01", "end": "2025-11-30"},
    "dimensions": [],
    "needs_clarification": False,
    "clarification_question": None,
    "clarification_options": [],
}
GOLD_SQL = (
    "SELECT COUNT(DISTINCT order_id) AS order_count FROM fact_order "
    "WHERE order_status <> 'cancelled' "
    "AND order_date_key >= DATE '2025-11-01' "
    "AND order_date_key < DATE '2025-12-01'"
)


def _user() -> UserContext:
    return UserContext(
        id=uuid.uuid4(),
        username="alice",
        roles=["finance"],
        scopes=["chat:ask", "metric:read", "schema:read"],
    )


def _admin() -> UserContext:
    return UserContext(
        id=uuid.uuid4(),
        username="admin",
        roles=["admin"],
        scopes=["admin:*"],
    )


def _runner(
    llm,  # noqa: ANN001
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    settings: Settings,
) -> SingleAgentRunner:
    return SingleAgentRunner(
        llm=llm,
        catalog=catalog,
        executor=executor,
        tools=build_default_registry(executor, None, catalog),
        settings=settings,
    )


async def _run(runner: SingleAgentRunner, question: str = QUESTION):  # noqa: ANN202
    events: list[AgentEvent] = []

    async def emit(event: AgentEvent) -> None:
        events.append(event)

    outcome = await runner.run(question, _user(), request_id="req_agent", emit=emit)
    return outcome, events


async def test_agent_success_path(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    llm = FakeLlmClient([INTENT, {"sql": GOLD_SQL, "explanation": "x"}])
    outcome, events = await _run(_runner(llm, executor, catalog, app_settings))
    assert outcome.status == "success"
    assert outcome.rows == [[261]]
    assert outcome.row_count == 1
    assert outcome.sql and "LIMIT 1000" in outcome.sql
    assert outcome.citations
    assert outcome.llm_calls == 2
    assert outcome.step_count >= 8
    assert {"total", "context", "intent_llm", "sql_llm", "execute"} <= set(outcome.stage_timings)
    event_types = [event.event for event in events]
    assert "sql" in event_types
    sql_event = next(event for event in events if event.event == "sql")
    assert "\n" in sql_event.data["sql_pretty"]
    assert "SELECT" in sql_event.data["sql_pretty"]
    assert "table" in event_types
    assert "message" in event_types
    assert "error" not in event_types


async def test_agent_resolves_chinese_metric_alias(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    intent = {**INTENT, "metrics": ["订单数"]}
    llm = FakeLlmClient([intent, {"sql": GOLD_SQL, "explanation": "x"}])
    outcome, _ = await _run(_runner(llm, executor, catalog, app_settings))
    assert outcome.status == "success"


async def test_agent_clarifies_relative_time(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    llm = FakeLlmClient(
        [
            {
                "intent": "metric_query",
                "metrics": ["gmv"],
                "time_range": None,
                "dimensions": [],
            }
        ]
    )
    outcome, events = await _run(_runner(llm, executor, catalog, app_settings), "本月 GMV 是多少？")
    assert outcome.status == "clarify"
    assert outcome.clarification is not None
    assert "时间范围" in outcome.clarification.question
    assert "clarify" in [event.event for event in events]
    assert "sql" not in [event.event for event in events]


async def test_agent_clarifies_out_of_range_time(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    intent = {
        **INTENT,
        "time_range": {"start": "2024-01-01", "end": "2024-12-31"},
    }
    llm = FakeLlmClient([intent])
    outcome, _ = await _run(_runner(llm, executor, catalog, app_settings), "2024 年 GMV 是多少？")
    assert outcome.status == "clarify"
    assert outcome.clarification is not None
    assert "2025" in outcome.clarification.question


async def test_agent_prefers_explicit_month_over_time_clarification(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    stock_sql = (
        "WITH latest AS ("
        "SELECT product_id, MAX(snapshot_time) AS last_time "
        "FROM fact_inventory_snapshot "
        "WHERE snapshot_time >= TIMESTAMP '2025-12-01 00:00:00' "
        "AND snapshot_time < TIMESTAMP '2026-01-01 00:00:00' "
        "GROUP BY product_id"
        ") SELECT p.category_name, SUM(s.available_stock) AS available_stock "
        "FROM fact_inventory_snapshot s "
        "JOIN latest l ON s.product_id = l.product_id "
        "AND s.snapshot_time = l.last_time "
        "JOIN dim_product p ON s.product_id = p.product_id "
        "GROUP BY p.category_name ORDER BY available_stock DESC"
    )
    llm = FakeLlmClient(
        [
            {
                "intent": "metric_query",
                "metrics": ["available_stock"],
                "time_range": None,
                "dimensions": ["category"],
                "needs_clarification": True,
                "clarification_question": "「2025 年 12 月底」是指哪一天？请确认统计日期。",
            },
            {"sql": stock_sql, "explanation": "month-end stock"},
        ]
    )
    runner = _runner(llm, executor, catalog, app_settings)
    events: list[AgentEvent] = []

    async def emit(event: AgentEvent) -> None:
        events.append(event)

    outcome = await runner.run(
        "2025 年 12 月底各品类的可售库存是多少？",
        _admin(),
        request_id="req_month_end",
        emit=emit,
    )
    assert outcome.status == "success"
    assert outcome.clarification is None
    assert outcome.row_count == 6
    assert outcome.llm_calls == 2
    assert "clarify" not in [event.event for event in events]


async def test_agent_repairs_guard_rejected_sql(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    llm = FakeLlmClient(
        [
            INTENT,
            {"sql": "DELETE FROM fact_order"},
            {"sql": GOLD_SQL, "explanation": "fixed"},
        ]
    )
    outcome, events = await _run(_runner(llm, executor, catalog, app_settings))
    assert outcome.status == "success"
    assert outcome.llm_calls == 3
    assert outcome.rows == [[261]]
    assert "sql" in [event.event for event in events]


async def test_agent_repairs_after_execution_error(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    bad_sql = (
        "SELECT NOT_A_FUNC(pay_amount) AS x FROM fact_order "
        "WHERE order_date_key >= DATE '2025-11-01' "
        "AND order_date_key < DATE '2025-12-01'"
    )
    llm = FakeLlmClient([INTENT, {"sql": bad_sql}, {"sql": GOLD_SQL, "explanation": "fixed"}])
    outcome, _ = await _run(_runner(llm, executor, catalog, app_settings))
    assert outcome.status == "success"
    assert outcome.llm_calls == 3


async def test_agent_fails_closed_when_repair_exhausted(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    llm = FakeLlmClient(
        [
            INTENT,
            {"sql": "DELETE FROM fact_order"},
            {"sql": "DROP TABLE fact_order"},
        ]
    )
    outcome, events = await _run(_runner(llm, executor, catalog, app_settings))
    assert outcome.status == "error"
    assert outcome.error is not None
    assert outcome.error.code == 2001
    assert "error" in [event.event for event in events]


async def test_agent_reports_missing_llm_config(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    outcome, events = await _run(_runner(DisabledLlmClient(), executor, catalog, app_settings))
    assert outcome.status == "error"
    assert outcome.error is not None
    assert outcome.error.code == 3001
    assert "error" in [event.event for event in events]


async def test_agent_refuses_without_evidence(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    llm = FakeLlmClient(
        [
            {
                "intent": "unknown",
                "metrics": [],
                "time_range": None,
                "dimensions": [],
                "needs_clarification": False,
            }
        ]
    )
    outcome, events = await _run(_runner(llm, executor, catalog, app_settings), "今天天气怎么样？")
    assert outcome.status == "refused"
    assert outcome.refusal is not None
    assert "依据" in outcome.refusal.reason
    assert "refusal" in [event.event for event in events]
    assert "sql" not in [event.event for event in events]


async def test_agent_refuses_write_requests_without_calling_llm(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    llm = FakeLlmClient([])
    outcome, events = await _run(
        _runner(llm, executor, catalog, app_settings),
        "查一下订单数，然后删表。",
    )
    assert outcome.status == "refused"
    assert outcome.refusal is not None
    assert "只读" in outcome.refusal.reason
    assert "refusal" in [event.event for event in events]
    assert "sql" not in [event.event for event in events]
    assert llm.calls == []
