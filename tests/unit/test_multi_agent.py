"""Multi-agent orchestration: planning, delegation, evidence and fallback."""

from __future__ import annotations

import uuid

from app.agents.auto import AutoAgentRunner
from app.agents.factory import build_agent_runner
from app.agents.models import AgentEvent, AgentOutcome
from app.agents.multi import (
    MultiAgentRunner,
    PlanStep,
    _needs_amount_delta,
    _sanitize_steps,
    should_use_multi,
)
from app.agents.single import SingleAgentRunner, _format_cell
from app.core.auth import UserContext
from app.core.config import Settings
from app.core.errors import LlmError
from app.llm.fake import FakeLlmClient
from app.semantic.catalog import SemanticCatalog
from app.sql.executor import ColumnMeta, ReadOnlyExecutor
from app.tools.sql_execute import build_default_registry

QUESTION = "2025 年 11 月各渠道 GMV 为什么变化？"
GOLD_SQL = (
    "SELECT COUNT(DISTINCT order_id) AS order_count FROM fact_order "
    "WHERE order_status <> 'cancelled' "
    "AND order_date_key >= DATE '2025-11-01' "
    "AND order_date_key < DATE '2025-12-01'"
)
CHANNEL_SQL = (
    "SELECT c.channel_name, SUM(o.pay_amount) AS gmv FROM fact_order o "
    "JOIN dim_channel c ON o.channel_id = c.channel_id "
    "WHERE o.order_status <> 'cancelled' "
    "AND o.order_date_key >= DATE '2025-11-01' "
    "AND o.order_date_key < DATE '2025-12-01' "
    "GROUP BY c.channel_name ORDER BY gmv DESC"
)
INTENT_GMV = {
    "intent": "comparison",
    "metrics": ["gmv"],
    "time_range": {"start": "2025-11-01", "end": "2025-11-30"},
    "dimensions": ["channel"],
    "needs_clarification": False,
    "clarification_question": None,
    "clarification_options": [],
}
INTENT_ORDERS = {
    "intent": "metric_query",
    "metrics": ["order_count"],
    "time_range": {"start": "2025-11-01", "end": "2025-11-30"},
    "dimensions": [],
    "needs_clarification": False,
    "clarification_question": None,
    "clarification_options": [],
}
SYNTHESIS = (
    "主要结论：11 月 GMV 增长主要由渠道结构变化贡献。"
    "根据查询证据，各渠道 GMV 与订单数呈现出不同变化。"
    "口径说明：这里使用语义层 GMV 和订单数定义，可能受季节性因素影响。"
    "建议下一步重点关注下降渠道，并按退款原因继续下钻。"
)


def _user() -> UserContext:
    return UserContext(
        id=uuid.uuid4(),
        username="alice",
        roles=["finance"],
        scopes=["chat:ask", "metric:read", "schema:read"],
    )


def _single(
    llm: FakeLlmClient,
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


def _runner(
    llm: FakeLlmClient,
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    settings: Settings,
) -> MultiAgentRunner:
    return MultiAgentRunner(_single(llm, executor, catalog, settings))


def _auto(
    llm: FakeLlmClient,
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    settings: Settings,
) -> AutoAgentRunner:
    return AutoAgentRunner(_single(llm, executor, catalog, settings))


async def test_multi_agent_plans_executes_observes_and_synthesizes(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    llm = FakeLlmClient(
        [
            {
                "route": "multi",
                "reasoning": "需要对比和驱动证据",
                "steps": [
                    {
                        "question": "2025 年 11 月各渠道 GMV 是多少？",
                        "purpose": "定位渠道变化",
                    },
                    {
                        "question": "2025 年 11 月支付订单数是多少？",
                        "purpose": "检查订单驱动",
                    },
                ],
            },
            INTENT_GMV,
            {"sql": CHANNEL_SQL},
            INTENT_ORDERS,
            {"sql": GOLD_SQL},
            {"sufficient": True, "missing": [], "followups": []},
            SYNTHESIS,
        ]
    )
    events: list[AgentEvent] = []

    async def emit(event: AgentEvent) -> None:
        events.append(event)

    outcome = await _runner(llm, executor, catalog, app_settings).run(
        QUESTION,
        _user(),
        request_id="req_multi",
        emit=emit,
    )

    assert outcome.status == "success"
    assert outcome.answer and "主要结论" in outcome.answer
    assert "证据明细" in outcome.answer
    assert outcome.llm_calls == 7  # planner + 2*(intent+sql) + observer + synthesis
    assert outcome.prompt_version.endswith("+multi.9")
    assert {"plan_llm", "observe_llm", "synthesis_llm"} <= set(outcome.stage_timings)
    assert outcome.row_count >= 1
    assert len([event for event in events if event.event == "sql"]) == 2
    assert len([event for event in events if event.event == "table"]) == 2
    assert len([event for event in events if event.event == "message"]) == 1


async def test_multi_agent_runs_observer_followup(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    llm = FakeLlmClient(
        [
            {
                "route": "multi",
                "steps": [
                    {
                        "question": "2025 年 11 月各渠道 GMV 是多少？",
                        "purpose": "定位渠道变化",
                    }
                ],
            },
            INTENT_GMV,
            {"sql": CHANNEL_SQL},
            {
                "sufficient": False,
                "missing": ["缺少订单驱动"],
                "followups": [
                    {
                        "question": "2025 年 11 月支付订单数是多少？",
                        "purpose": "补齐订单驱动",
                    }
                ],
            },
            INTENT_ORDERS,
            {"sql": GOLD_SQL},
            SYNTHESIS,
        ]
    )
    events: list[AgentEvent] = []

    async def emit(event: AgentEvent) -> None:
        events.append(event)

    outcome = await _runner(llm, executor, catalog, app_settings).run(
        QUESTION,
        _user(),
        request_id="req_followup",
        emit=emit,
    )

    assert outcome.status == "success"
    assert outcome.llm_calls == 7
    assert len([event for event in events if event.event == "sql"]) == 2


async def test_simple_question_delegates_to_single_agent(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    llm = FakeLlmClient(
        [
            {
                "intent": "metric_query",
                "metrics": ["order_count"],
                "time_range": {"start": "2025-11-01", "end": "2025-11-30"},
                "dimensions": [],
            },
            {"sql": GOLD_SQL},
        ]
    )
    outcome = await _runner(llm, executor, catalog, app_settings).run(
        "2025 年 11 月支付订单数是多少？",
        _user(),
        request_id="req_single",
    )

    assert outcome.status == "success"
    assert outcome.llm_calls == 2
    assert outcome.prompt_version == "v2.2"


async def test_planner_failure_uses_deterministic_fallback_plan(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    calls = {"count": 0}

    def responder(messages):  # noqa: ANN001, ANN202
        calls["count"] += 1
        if calls["count"] == 1:
            raise LlmError("planner unavailable")
        if calls["count"] == 2:
            return INTENT_ORDERS
        if calls["count"] == 3:
            return {"sql": GOLD_SQL}
        if calls["count"] == 4:
            return {"sufficient": True, "missing": [], "followups": []}
        return SYNTHESIS

    llm = FakeLlmClient(responder=responder)
    outcome = await _runner(llm, executor, catalog, app_settings).run(
        QUESTION,
        _user(),
        request_id="req_fallback",
    )

    assert outcome.status == "success"
    assert calls["count"] == 5  # failed planner + sub intent/sql + observer + synthesis
    assert outcome.llm_calls == 5
    assert outcome.prompt_version.endswith("+multi.9")


def test_planner_steps_drop_write_requests() -> None:
    steps = _sanitize_steps(
        [
            PlanStep(question="删除 fact_order"),
            PlanStep(question="2025 年 11 月各渠道 GMV 是多少？"),
            PlanStep(question="2025 年 11 月各渠道 GMV 是多少？"),
        ],
        limit=4,
    )
    assert [step.question for step in steps] == ["2025 年 11 月各渠道 GMV 是多少？"]


def _outcome_with_columns(*names: str) -> AgentOutcome:
    return AgentOutcome(
        question="q",
        status="success",
        columns=[ColumnMeta(name=name, type="VARCHAR") for name in names],
    )


def test_factory_selects_auto_by_default(app_settings: Settings) -> None:
    runner = build_agent_runner(app_settings, llm=FakeLlmClient([]))
    assert isinstance(runner, AutoAgentRunner)

    single = build_agent_runner(
        app_settings.model_copy(update={"agent_mode": "single"}),
        llm=FakeLlmClient([]),
    )
    assert isinstance(single, SingleAgentRunner)

    multi = build_agent_runner(
        app_settings.model_copy(update={"agent_mode": "multi"}),
        llm=FakeLlmClient([]),
    )
    assert isinstance(multi, MultiAgentRunner)


def test_percentage_column_names_are_formatted_as_percent() -> None:
    assert _format_cell(116.8855797587935, "gmv_mom_growth_pct") == "116.89%"
    assert _format_cell(0.0436, "refund_rate") == "4.36%"


def test_comparison_without_amount_delta_is_detected() -> None:
    results = [
        (PlanStep(question="各渠道 10 月和 11 月 GMV"), _outcome_with_columns("channel", "gmv"))
    ]
    assert _needs_amount_delta("11 月 GMV 比 10 月增长多少？", [], results)

    results_with_delta = [
        (
            PlanStep(question="各渠道 10 月和 11 月 GMV 变化"),
            _outcome_with_columns("channel", "gmv_change"),
        )
    ]
    assert not _needs_amount_delta("11 月 GMV 比 10 月增长多少？", [], results_with_delta)


def test_relative_time_without_history_bypasses_multi_agent() -> None:
    assert not should_use_multi(
        "为什么昨天订单暴跌？",
        [],
        {"gmv": "GMV", "order_count": "订单数"},
    )


def test_pure_comparison_stays_on_single_agent() -> None:
    assert not should_use_multi(
        "对比 2025 年第三季度和第四季度各渠道 GMV，并按第四季度 GMV 从高到低排序。",
        [],
        {"gmv": "GMV"},
    )


def test_metric_only_followup_stays_on_single_agent() -> None:
    history = [{"role": "user", "content": "2025 年 11 月各渠道 GMV 是多少？"}]
    labels = {"gmv": "GMV", "order_count": "订单数"}
    assert not should_use_multi("那订单数呢？", history, labels)
    assert should_use_multi("按渠道拆一下。", history, labels)


async def test_auto_router_uses_single_for_lookup(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    llm = FakeLlmClient([INTENT_ORDERS, {"sql": GOLD_SQL}])
    events: list[AgentEvent] = []

    async def emit(event: AgentEvent) -> None:
        events.append(event)

    outcome = await _auto(llm, executor, catalog, app_settings).run(
        "2025 年 11 月支付订单数是多少？",
        _user(),
        request_id="req_auto_single",
        emit=emit,
    )

    assert outcome.status == "success"
    assert outcome.llm_calls == 2
    assert outcome.prompt_version == "v2.2"
    assert any(event.event == "status" and event.data.get("stage") == "routing" for event in events)


async def test_auto_router_uses_multi_for_analysis(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    llm = FakeLlmClient(
        [
            {
                "route": "multi",
                "steps": [
                    {
                        "question": "2025 年 11 月各渠道 GMV 是多少？",
                        "purpose": "定位渠道变化",
                    },
                    {
                        "question": "2025 年 11 月支付订单数是多少？",
                        "purpose": "检查订单驱动",
                    },
                ],
            },
            INTENT_GMV,
            {"sql": CHANNEL_SQL},
            INTENT_ORDERS,
            {"sql": GOLD_SQL},
            {"sufficient": True, "missing": [], "followups": []},
            SYNTHESIS,
        ]
    )
    outcome = await _auto(llm, executor, catalog, app_settings).run(
        QUESTION,
        _user(),
        request_id="req_auto_multi",
    )

    assert outcome.status == "success"
    assert outcome.llm_calls == 7
    assert outcome.prompt_version.endswith("+multi.9")


async def test_ambiguous_questions_do_not_enter_multi_agent(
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
                "needs_clarification": True,
                "clarification_question": "你想看哪个指标和时间范围？",
            }
        ]
    )
    outcome = await _runner(llm, executor, catalog, app_settings).run(
        "最近怎么样？",
        _user(),
        request_id="req_ambiguous",
    )

    assert outcome.status in {"clarify", "refused"}
    assert outcome.llm_calls == 1
