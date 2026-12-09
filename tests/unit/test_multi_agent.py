"""Multi-agent orchestration: planning, parallel execution, evidence and fallback."""

from __future__ import annotations

import asyncio
import uuid

from app.agents.auto import AutoAgentRunner
from app.agents.factory import build_agent_runner
from app.agents.models import AgentEvent, AgentOutcome
from app.agents.multi import (
    MultiAgentRunner,
    PlanStep,
    _history_reason_followup,
    _needs_amount_delta,
    _needs_net_gmv,
    _needs_period_split,
    _needs_prior_quarter,
    _needs_reason_cross,
    _needs_scale_baseline,
    _precomputed_intent,
    _reason_cross_followup,
    _sanitize_steps,
    _select_rows,
    should_use_multi,
)
from app.agents.plan_templates import build_template_plan
from app.agents.single import SingleAgentRunner, _format_cell
from app.core.auth import UserContext
from app.core.config import Settings
from app.core.errors import LlmError
from app.llm.fake import FakeLlmClient
from app.semantic.catalog import SemanticCatalog
from app.sql.executor import ColumnMeta, ReadOnlyExecutor
from app.tools.sql_execute import build_default_registry

QUESTION = "2025 年 11 月各渠道 GMV 为什么变化？"
COMPARISON_QUESTION = "2025 年 11 月 GMV 相比 10 月增长多少？主要原因是什么？"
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
STRUCTURED_STEPS = [
    {
        "question": "2025 年 11 月各渠道 GMV 是多少？",
        "purpose": "定位渠道变化",
        "intent": "comparison",
        "metrics": ["gmv"],
        "time_range": {"start": "2025-11-01", "end": "2025-11-30"},
        "dimensions": ["channel"],
    },
    {
        "question": "2025 年 11 月支付订单数是多少？",
        "purpose": "检查订单驱动",
        "intent": "metric_query",
        "metrics": ["order_count"],
        "time_range": {"start": "2025-11-01", "end": "2025-11-30"},
        "dimensions": [],
    },
]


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


def _serial(settings: Settings) -> Settings:
    return settings.model_copy(
        update={"multi_agent_max_parallel": 1, "multi_agent_plan_templates": False}
    )


async def test_multi_agent_plans_executes_and_synthesizes(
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
            SYNTHESIS,
        ]
    )
    events: list[AgentEvent] = []

    async def emit(event: AgentEvent) -> None:
        events.append(event)

    outcome = await _runner(
        llm,
        executor,
        catalog,
        _serial(app_settings),
    ).run(
        QUESTION,
        _user(),
        request_id="req_multi",
        emit=emit,
    )

    assert outcome.status == "success"
    assert outcome.answer and "主要结论" in outcome.answer
    assert "证据明细" in outcome.answer
    assert outcome.llm_calls == 6  # planner + 2*(intent+sql) + synthesis
    assert outcome.prompt_version.endswith("+multi.12")
    assert {"plan_llm", "observer", "synthesis_llm", "subqueries_wall"} <= set(
        outcome.stage_timings
    )
    assert "observe_llm" not in outcome.stage_timings
    assert outcome.row_count >= 1
    assert len([event for event in events if event.event == "sql"]) == 2
    assert len([event for event in events if event.event == "table"]) == 2
    assert len([event for event in events if event.event == "message"]) == 1


async def test_structured_plan_skips_intent_llm(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    llm = FakeLlmClient(
        [
            {"route": "multi", "reasoning": "结构化计划", "steps": STRUCTURED_STEPS},
            {"sql": CHANNEL_SQL},
            {"sql": GOLD_SQL},
            SYNTHESIS,
        ]
    )
    events: list[AgentEvent] = []

    async def emit(event: AgentEvent) -> None:
        events.append(event)

    outcome = await _runner(
        llm,
        executor,
        catalog,
        _serial(app_settings),
    ).run(
        QUESTION,
        _user(),
        request_id="req_structured",
        emit=emit,
    )

    assert outcome.status == "success"
    assert outcome.llm_calls == 4  # planner + 2 SQL + synthesis
    assert "intent_llm" not in outcome.stage_timings
    assert len([event for event in events if event.event == "sql"]) == 2


async def test_deterministic_observer_adds_delta_followup(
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
                        "intent": "comparison",
                        "metrics": ["gmv"],
                        "time_range": {"start": "2025-11-01", "end": "2025-11-30"},
                        "dimensions": ["channel"],
                    }
                ],
            },
            {"sql": CHANNEL_SQL},
            INTENT_GMV,
            {"sql": CHANNEL_SQL},
            SYNTHESIS,
        ]
    )
    events: list[AgentEvent] = []

    async def emit(event: AgentEvent) -> None:
        events.append(event)

    outcome = await _runner(
        llm,
        executor,
        catalog,
        _serial(app_settings),
    ).run(
        COMPARISON_QUESTION,
        _user(),
        request_id="req_delta",
        emit=emit,
    )

    assert outcome.status == "success"
    assert outcome.llm_calls == 5  # planner + 2 queries + synthesis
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


async def test_planner_retries_once(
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
            return {"route": "multi", "steps": STRUCTURED_STEPS}
        if calls["count"] == 3:
            return {"sql": CHANNEL_SQL}
        if calls["count"] == 4:
            return {"sql": GOLD_SQL}
        return SYNTHESIS

    llm = FakeLlmClient(responder=responder)
    outcome = await _runner(
        llm,
        executor,
        catalog,
        _serial(app_settings),
    ).run(
        QUESTION,
        _user(),
        request_id="req_retry",
    )

    assert outcome.status == "success"
    assert calls["count"] == 5  # failed planner + retried plan + 2 SQL + synthesis
    assert outcome.llm_calls == 4
    assert outcome.prompt_version.endswith("+multi.12")


async def test_planner_failure_falls_back_to_one_query(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    calls = {"count": 0}

    def responder(messages):  # noqa: ANN001, ANN202
        calls["count"] += 1
        if calls["count"] <= 2:
            raise LlmError("planner unavailable")
        if calls["count"] == 3:
            return INTENT_ORDERS
        if calls["count"] == 4:
            return {"sql": GOLD_SQL}
        return SYNTHESIS

    llm = FakeLlmClient(responder=responder)
    outcome = await _runner(llm, executor, catalog, _serial(app_settings)).run(
        QUESTION,
        _user(),
        request_id="req_fallback",
    )

    assert outcome.status == "success"
    assert calls["count"] == 5
    assert outcome.llm_calls == 3
    assert outcome.prompt_version.endswith("+multi.12")


async def test_parallel_steps_respect_concurrency_limit(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    app_settings: Settings,
    monkeypatch,  # noqa: ANN001
) -> None:
    settings = app_settings.model_copy(update={"multi_agent_max_parallel": 2})
    runner = _runner(FakeLlmClient([]), executor, catalog, settings)
    active = 0
    max_active = 0

    async def fake_run_sub(step, user, **kwargs):  # noqa: ANN001, ANN202
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.02)
        active -= 1
        return AgentOutcome(question=step.question, status="success", answer="ok")

    monkeypatch.setattr(runner, "_run_sub_question", fake_run_sub)

    async def emit(event):  # noqa: ANN001, ANN202
        return None

    steps = [PlanStep(question=f"子问题 {index}") for index in range(3)]
    results = await runner._run_steps(
        steps,
        _user(),
        request_id="req_parallel",
        conversation_id=None,
        agent_run_id=None,
        data_source_id=None,
        retriever=None,
        history=[],
        memories=[],
        emit=emit,
        start_index=0,
        kind="attribution",
    )

    assert max_active == 2
    assert [outcome.question for _step, outcome in results] == [step.question for step in steps]


def test_evidence_selection_keeps_numeric_extremes() -> None:
    rows = [[f"channel-{index}", index] for index in range(1, 7)]
    selected = _select_rows(rows, ["channel", "gmv"], 5)
    assert ["channel-6", 6] in selected
    assert ["channel-1", 1] in selected
    assert len(selected) <= 5
    assert _select_rows(rows[:3], ["channel", "gmv"], 5) == rows[:3]


def test_plan_templates_cover_common_patterns(catalog: SemanticCatalog) -> None:
    metrics = catalog.accessible_metrics(["admin"])
    glossary = catalog.bundle.glossary

    attribution = build_template_plan(
        "对比 2025 年 11 月和 12 月，哪个渠道 GMV 下降最多？为什么？",
        [],
        metrics,
        glossary,
    )
    assert attribution is not None
    assert len(attribution.steps) == 2
    assert all("gmv" in step.metrics for step in attribution.steps)
    assert all(step.dimensions == ("channel",) for step in attribution.steps)

    tradeoff = build_template_plan(
        "2025 年 11 月 GMV 涨但退款率也涨，哪个影响更大？",
        [],
        metrics,
        glossary,
    )
    assert tradeoff is not None
    assert len(tradeoff.steps) == 1
    assert "净 GMV" in tradeoff.steps[0].question

    refund_tradeoff = build_template_plan(
        "2025 年 9 月私域社群退款率很高，值得继续投吗？",
        [],
        metrics,
        glossary,
    )
    assert refund_tradeoff is not None
    assert "gmv" in refund_tradeoff.steps[0].metrics
    assert "order_count" in refund_tradeoff.steps[0].metrics

    old_customer = build_template_plan(
        "2025 年第三季度老客 GMV 下降但订单数上升，增长质量怎么样？",
        [],
        metrics,
        glossary,
    )
    assert old_customer is not None
    assert "old_user_order_count" in old_customer.steps[0].metrics
    assert "order_count" not in old_customer.steps[0].metrics

    refund_comparison = build_template_plan(
        "对比 2025 年 3 月和 4 月，哪个品类退款金额增加最多？为什么？",
        [],
        metrics,
        glossary,
    )
    assert refund_comparison is not None
    assert len(refund_comparison.steps) == 4
    assert sum(step.dimensions == ("category",) for step in refund_comparison.steps) == 2

    driver_followup = build_template_plan(
        "按渠道拆一下，哪个渠道下降最多，为什么？",
        [{"role": "user", "content": "2025 年 9 月 GMV 比 8 月下降了多少百分比？"}],
        metrics,
        glossary,
    )
    assert driver_followup is not None
    assert all("order_count" in step.metrics for step in driver_followup.steps)

    followup = build_template_plan(
        "那新客呢？",
        [{"role": "user", "content": "2025 年 11 月各渠道 GMV 是多少？"}],
        metrics,
        glossary,
    )
    assert followup is not None
    assert len(followup.steps) == 2
    assert all("new_user_gmv" in step.metrics for step in followup.steps)

    refund_followup = build_template_plan(
        "它的退款原因呢？",
        [
            {"role": "user", "content": "2025 年退款金额最高的品类是哪个？"},
            {
                "role": "assistant",
                "content": "结果：category_name=数码；refund_amount=36,070.27",
            },
        ],
        metrics,
        glossary,
    )
    assert refund_followup is not None
    assert any("数码" in step.question for step in refund_followup.steps)

    assert build_template_plan("今天天气怎么样？", [], metrics, glossary) is None


async def test_template_plan_skips_planner_llm(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    settings = app_settings.model_copy(
        update={"multi_agent_max_parallel": 1, "multi_agent_plan_templates": True}
    )
    llm = FakeLlmClient([{"sql": CHANNEL_SQL}, SYNTHESIS])
    outcome = await _runner(llm, executor, catalog, settings).run(
        QUESTION,
        _user(),
        request_id="req_template",
    )

    assert outcome.status == "success"
    assert outcome.llm_calls == 2  # one SQL + synthesis, no planner LLM
    assert "plan_template" in outcome.stage_timings
    assert "plan_llm" not in outcome.stage_timings
    assert outcome.prompt_version.endswith("+multi.12")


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
        row_count=1,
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


def test_precomputed_intent_is_typed_and_validated() -> None:
    intent = _precomputed_intent(
        PlanStep(
            question="2025 年 11 月各渠道 GMV",
            intent="comparison",
            metrics=["gmv"],
            time_range={"start": "2025-11-01", "end": "2025-11-30"},
            dimensions=["channel"],
        )
    )
    assert intent is not None
    assert intent.metrics == ["gmv"]
    assert intent.dimensions == ["channel"]
    assert intent.time_range is not None
    assert intent.time_range.start.isoformat() == "2025-11-01"

    assert _precomputed_intent(PlanStep(question="没有指标")) is None
    assert (
        _precomputed_intent(
            PlanStep(
                question="坏时间",
                metrics=["gmv"],
                time_range={"start": "not-a-date", "end": "2025-11-30"},
            )
        )
        is None
    )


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


def test_reason_cross_detects_top_brand_without_reason() -> None:
    outcome = AgentOutcome(
        question="品牌退款",
        status="success",
        row_count=2,
        columns=[
            ColumnMeta(name="brand", type="VARCHAR"),
            ColumnMeta(name="refund_amount", type="DECIMAL"),
        ],
        rows=[["云舟", 25290.07], ["晨露", 20352.10]],
    )
    result = _needs_reason_cross(
        "2025 年退款金额最高的品牌是什么？主要退款原因是什么？",
        [(PlanStep(question="各品牌退款金额"), outcome)],
    )
    assert result is not None
    assert result[0] == "brand"
    assert result[1] == "云舟"


def test_reason_cross_detects_top_province_and_builds_filtered_followup() -> None:
    outcome = AgentOutcome(
        question="各省退款金额",
        status="success",
        row_count=2,
        columns=[
            ColumnMeta(name="province", type="VARCHAR"),
            ColumnMeta(name="refund_amount", type="DECIMAL"),
            ColumnMeta(name="refund_rate", type="DOUBLE"),
        ],
        rows=[["浙江省", 16694.22, 0.062], ["广东省", 36432.77, 0.0758]],
    )
    step = PlanStep(
        question="2025 年各省退款金额",
        time_range={"start": "2025-01-01", "end": "2025-12-31"},
    )
    result = _needs_reason_cross(
        "2025 年退款金额最高的省份是什么？主要退款原因是什么？",
        [(step, outcome)],
    )
    assert result is not None
    dimension, top, base = result
    assert dimension == "province"
    assert top == "广东省"

    followup = _reason_cross_followup(dimension, top, base)
    assert "广东省" in followup.question
    assert "2025年" in followup.question
    assert followup.metrics == ["refund_amount"]
    assert followup.dimensions == ["refund_reason"]


def test_reason_cross_uses_history_for_followup_turn() -> None:
    outcome = AgentOutcome(
        question="各省退款金额",
        status="success",
        row_count=2,
        columns=[
            ColumnMeta(name="province", type="VARCHAR"),
            ColumnMeta(name="refund_amount", type="DECIMAL"),
        ],
        rows=[["浙江省", 16694.22], ["广东省", 36432.77]],
    )
    history = [
        {"role": "user", "content": "2025 年退款金额最高的省份是什么？"},
        {"role": "assistant", "content": "2025 年退款金额最高的省份是广东省。"},
    ]
    result = _needs_reason_cross(
        "那主要原因是什么？",
        [(PlanStep(question="各省退款金额"), outcome)],
        history,
    )
    assert result is not None
    assert result[0] == "province"
    assert result[1] == "广东省"


def test_history_reason_followup_carries_region() -> None:
    history = [
        {"role": "user", "content": "2025 年 9 月退款金额最高的区域是什么？"},
        {
            "role": "assistant",
            "content": "结果：region=华中；refund_amount=4,653.54 使用指标：退款金额。",
        },
    ]
    step = _history_reason_followup("主要原因是什么？", history)
    assert step is not None
    assert step.question == "2025年9月华中区域各退款原因的退款金额分别是多少？"
    assert step.time_range == {"start": "2025-09-01", "end": "2025-09-30"}
    assert step.metrics == ["refund_amount"]
    assert step.dimensions == ["refund_reason"]


def test_history_reason_followup_carries_province_without_suffix() -> None:
    history = [
        {"role": "user", "content": "2025 年 10 月退款金额最高的省份是什么？"},
        {
            "role": "assistant",
            "content": "结果：province=云南省；refund_amount=2,799.62",
        },
    ]
    step = _history_reason_followup("主要原因是什么？", history)
    assert step is not None
    assert step.question == "2025年10月云南省各退款原因的退款金额分别是多少？"
    assert step.time_range == {"start": "2025-10-01", "end": "2025-10-31"}


def test_history_reason_followup_skips_explicit_reason_question() -> None:
    history = [
        {"role": "user", "content": "2025 年 9 月退款金额最高的区域是什么？"},
        {"role": "assistant", "content": "结果：region=华中；refund_amount=4,653.54"},
    ]
    assert _history_reason_followup("华中各退款原因是什么？", history) is None


def test_history_reason_followup_requires_prior_dimension() -> None:
    history = [
        {"role": "user", "content": "2025 年 9 月退款金额是多少？"},
        {"role": "assistant", "content": "结果：refund_amount=10,015.87"},
    ]
    assert _history_reason_followup("主要原因是什么？", history) is None


def test_history_reason_followup_uses_only_the_immediate_prior_answer() -> None:
    history = [
        {"role": "user", "content": "2025 年 9 月退款金额最高的区域是什么？"},
        {"role": "assistant", "content": "结果：region=华中；refund_amount=4,653.54"},
        {"role": "user", "content": "那整体退款金额呢？"},
        {"role": "assistant", "content": "结果：refund_amount=10,015.87"},
    ]
    assert _history_reason_followup("主要原因是什么？", history) is None


def test_history_reason_followup_requires_a_ranking_prior_question() -> None:
    history = [
        {"role": "user", "content": "2025 年 9 月各区域退款金额是多少？"},
        {"role": "assistant", "content": "结果：region=华中；refund_amount=4,653.54"},
    ]
    assert _history_reason_followup("主要原因是什么？", history) is None


def test_should_use_multi_accepts_history_reason_followup() -> None:
    history = [
        {"role": "user", "content": "2025 年 9 月退款金额最高的区域是什么？"},
        {"role": "assistant", "content": "结果：region=华中；refund_amount=4,653.54"},
    ]
    assert should_use_multi("主要原因是什么？", history, {"refund_amount": "退款金额"})


def test_reason_cross_prefers_amount_over_rate_for_top_region() -> None:
    outcome = AgentOutcome(
        question="各区域退款",
        status="success",
        row_count=2,
        columns=[
            ColumnMeta(name="region", type="VARCHAR"),
            ColumnMeta(name="refund_rate", type="DOUBLE"),
            ColumnMeta(name="refund_amount", type="DECIMAL"),
        ],
        rows=[["华东", 0.0758, 100.0], ["华南", 0.062, 500.0]],
    )
    result = _needs_reason_cross(
        "2025 年退款金额最高的区域是什么？主要退款原因是什么？",
        [(PlanStep(question="各区域退款"), outcome)],
    )
    assert result is not None
    assert result[0] == "region"
    assert result[1] == "华南"

    followup = _reason_cross_followup(*result)
    assert "华南区域" in followup.question


def test_reason_cross_skips_when_reason_is_already_selected() -> None:
    outcome = AgentOutcome(
        question="各省退款原因",
        status="success",
        row_count=1,
        columns=[
            ColumnMeta(name="province", type="VARCHAR"),
            ColumnMeta(name="refund_reason", type="VARCHAR"),
            ColumnMeta(name="refund_amount", type="DECIMAL"),
        ],
        rows=[["广东省", "价格保护", 36432.77]],
    )
    assert (
        _needs_reason_cross(
            "2025 年退款金额最高的省份是什么？主要退款原因是什么？",
            [(PlanStep(question="各省退款原因"), outcome)],
        )
        is None
    )


def test_refund_tradeoff_requires_scale_baseline() -> None:
    results = [
        (
            PlanStep(question="私域社群退款率"),
            _outcome_with_columns("refund_rate", "refund_amount"),
        )
    ]
    assert _needs_scale_baseline("2025 年 9 月私域社群退款率很高，值得继续投吗？", [], results)
    assert not _needs_scale_baseline(
        "2025 年 9 月私域社群退款率很高，值得继续投吗？",
        [],
        [(PlanStep(question="私域社群 GMV"), _outcome_with_columns("gmv", "refund_rate"))],
    )


def test_driver_query_must_keep_comparison_periods() -> None:
    step = PlanStep(question="2025 年 11 月和 12 月，搜索引擎的订单数和客单价分别是多少？")
    assert _needs_period_split(step, _outcome_with_columns("order_count", "aov"))
    assert not _needs_period_split(step, _outcome_with_columns("month", "order_count", "aov"))
    assert not _needs_period_split(step, _outcome_with_columns("order_count_change", "aov"))


def test_quarter_growth_needs_prior_quarter() -> None:
    results = [
        (PlanStep(question="2025 年第四季度新客 GMV"), _outcome_with_columns("new_user_gmv"))
    ]
    assert _needs_prior_quarter("第四季度新客 GMV 增长质量怎么样？", [], results)
    results_with_q3 = [
        (
            PlanStep(question="2025 年第三季度和第四季度新客 GMV"),
            _outcome_with_columns("month", "gmv"),
        )
    ]
    assert _needs_prior_quarter("第四季度新客 GMV 增长质量怎么样？", [], results_with_q3) is None


def test_gmv_refund_tradeoff_needs_net_gmv() -> None:
    results = [
        (
            PlanStep(question="11 月 GMV 和退款金额"),
            _outcome_with_columns("gmv", "refund_amount"),
        )
    ]
    assert _needs_net_gmv("2025 年 11 月 GMV 涨但退款率也涨，哪个影响更大？", [], results)
    assert not _needs_net_gmv(
        "2025 年 11 月 GMV 是多少？",
        [],
        results,
    )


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


def test_ranking_and_filter_questions_stay_on_single_agent() -> None:
    labels = {"refund_amount": "退款金额", "order_count": "订单数"}
    assert not should_use_multi(
        "2025 年退款金额超过 1 万元的退款原因有哪些？",
        [],
        labels,
    )
    assert not should_use_multi(
        "2025 年各渠道订单数最多的品类分别是哪个？",
        [],
        {"order_count": "订单数"},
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
            {"route": "multi", "steps": STRUCTURED_STEPS},
            {"sql": CHANNEL_SQL},
            {"sql": GOLD_SQL},
            SYNTHESIS,
        ]
    )
    outcome = await _auto(llm, executor, catalog, _serial(app_settings)).run(
        QUESTION,
        _user(),
        request_id="req_auto_multi",
    )

    assert outcome.status == "success"
    assert outcome.llm_calls == 4
    assert outcome.prompt_version.endswith("+multi.12")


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
