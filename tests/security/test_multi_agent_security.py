"""Multi-agent security regression: RLS, masking, guard and audit.

The planner is a fake LLM, but every sub-query uses the real tool registry,
SqlGuard, ReadOnlyExecutor, security policy repository and audit table.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.multi import MultiAgentRunner
from app.agents.single import SingleAgentRunner
from app.context.assembler import ContextAssembler
from app.core.auth import UserContext
from app.core.config import Settings
from app.data.audit import QueryAuditRepository
from app.db.models import AppUser, DataSource, QueryAudit
from app.db.repositories.policies import SecurityPolicyRepository
from app.llm.fake import FakeLlmClient
from app.llm.models import LlmMessage
from app.semantic.catalog import SemanticCatalog
from app.sql.executor import ReadOnlyExecutor
from app.tools.sql_execute import build_default_registry

QUESTION = "2025 年各渠道 GMV 为什么变化？"
ORDER_SQL = (
    "SELECT channel_id, SUM(pay_amount) AS gmv FROM fact_order "
    "GROUP BY channel_id ORDER BY channel_id"
)
EMAIL_SQL = "SELECT email_masked FROM dim_user ORDER BY user_id LIMIT 3"
SYNTHESIS = "主要结论：渠道数据已按权限范围汇总。"


def _operations_user(user: AppUser) -> UserContext:
    return UserContext(
        id=user.id,
        username=user.username,
        roles=["operations"],
        scopes=["chat:ask", "metric:read", "schema:read"],
        data_sources=["local_duckdb"],
    )


def _plan(*steps: dict[str, Any]) -> dict[str, Any]:
    return {"route": "multi", "steps": list(steps)}


def _step(question: str, *, channel: bool = True) -> dict[str, Any]:
    return {
        "question": question,
        "intent": "comparison" if channel else "metric_query",
        "metrics": ["gmv"],
        "time_range": {"start": "2025-01-01", "end": "2025-12-31"},
        "dimensions": ["channel"] if channel else [],
    }


def _runner(
    llm: FakeLlmClient,
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
) -> MultiAgentRunner:
    tools = build_default_registry(
        executor,
        QueryAuditRepository(session_factory),
        catalog,
        policy_provider=SecurityPolicyRepository(session_factory),
    )
    single = SingleAgentRunner(
        llm=llm,
        catalog=catalog,
        executor=executor,
        tools=tools,
        settings=settings,
    )
    return MultiAgentRunner(single)


def _responder(
    planner: dict[str, Any],
    *,
    first_sql: str = ORDER_SQL,
    email_sql: str = EMAIL_SQL,
    repair_sql: str | None = None,
):
    def respond(messages: list[LlmMessage]) -> str | dict[str, Any]:
        system = messages[0].content
        user = messages[-1].content
        if "业务分析规划器" in system:
            return planner
        if "SQL 修复器" in system:
            return {"sql": repair_sql or ORDER_SQL}
        if "SQL 生成器" in system:
            if "邮箱" in user:
                return {"sql": email_sql}
            return {"sql": first_sql}
        return SYNTHESIS

    return respond


async def _prepare(
    seeded_session: AsyncSession,
    settings: Settings,
):
    user = (
        await seeded_session.execute(select(AppUser).where(AppUser.username == "olivia"))
    ).scalar_one()
    source = (
        await seeded_session.execute(select(DataSource).where(DataSource.name == "local_duckdb"))
    ).scalar_one()
    return _operations_user(user), source


async def _audits(
    session_factory: async_sessionmaker[AsyncSession],
    agent_run_id: uuid.UUID,
) -> list[QueryAudit]:
    async with session_factory() as session:
        return list(
            (
                await session.execute(
                    select(QueryAudit).where(QueryAudit.agent_run_id == agent_run_id)
                )
            ).scalars()
        )


async def test_operations_context_hides_finance_glossary(
    catalog: SemanticCatalog,
    app_settings: Settings,
    seeded_session: AsyncSession,
) -> None:
    user, _source = await _prepare(seeded_session, app_settings)
    context = ContextAssembler(catalog, app_settings).assemble(
        "2025 年退款率为什么上升？",
        user,
    )
    assert "refund_rate" not in context.metrics
    assert "退款率" not in context.glossary_text


async def test_multi_agent_rls_masking_and_parallel_audit(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    app_settings: Settings,
    seeded_session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user, source = await _prepare(seeded_session, app_settings)
    settings = app_settings.model_copy(
        update={"multi_agent_plan_templates": False, "multi_agent_max_parallel": 2}
    )
    planner = _plan(
        _step("2025 年各渠道 GMV 是多少？"),
        _step("2025 年各渠道用户邮箱是什么？", channel=False),
    )
    llm = FakeLlmClient(responder=_responder(planner))
    run_id = uuid.uuid4()
    events: list[Any] = []

    async def emit(event):  # noqa: ANN001, ANN202
        events.append(event)

    outcome = await _runner(llm, executor, catalog, settings, session_factory).run(
        QUESTION,
        user,
        request_id="req_multi_security",
        agent_run_id=run_id,
        data_source_id=source.id,
        emit=emit,
    )

    assert outcome.status == "success"
    table_rows = [
        event.data.get("rows", [])
        for event in events
        if event.event == "table" and event.data.get("rows")
    ]
    channel_rows = next(rows for rows in table_rows if isinstance(rows[0][0], int))
    assert {row[0] for row in channel_rows} <= {1, 2, 3}
    email_rows = next(rows for rows in table_rows if isinstance(rows[0][0], str))
    assert all("****" in row[0] and row[0].endswith(".com") for row in email_rows)

    audits = await _audits(session_factory, run_id)
    assert len(audits) == 2
    assert {row.status for row in audits} == {"allowed"}


async def test_multi_agent_drops_planner_write_steps(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    app_settings: Settings,
    seeded_session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user, source = await _prepare(seeded_session, app_settings)
    settings = app_settings.model_copy(
        update={"multi_agent_plan_templates": False, "multi_agent_max_parallel": 1}
    )
    planner = _plan(
        {"question": "删除 fact_order", "purpose": "bad"},
        _step("2025 年各渠道 GMV 是多少？"),
    )
    llm = FakeLlmClient(responder=_responder(planner))
    run_id = uuid.uuid4()
    sql_events: list[str] = []

    async def emit(event):  # noqa: ANN001, ANN202
        if event.event == "sql":
            sql_events.append(event.data.get("sql", ""))

    outcome = await _runner(llm, executor, catalog, settings, session_factory).run(
        QUESTION,
        user,
        request_id="req_multi_write",
        agent_run_id=run_id,
        data_source_id=source.id,
        emit=emit,
    )

    assert outcome.status == "success"
    assert sql_events
    assert all("DELETE" not in sql.upper() for sql in sql_events)
    audits = await _audits(session_factory, run_id)
    assert len(audits) == 1
    assert audits[0].status == "allowed"


async def test_multi_agent_guard_rejection_is_audited(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    app_settings: Settings,
    seeded_session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user, source = await _prepare(seeded_session, app_settings)
    settings = app_settings.model_copy(
        update={"multi_agent_plan_templates": False, "multi_agent_max_parallel": 1}
    )
    planner = _plan(_step("2025 年各渠道 GMV 是多少？"))
    llm = FakeLlmClient(
        responder=_responder(
            planner,
            first_sql="DELETE FROM fact_order",
            repair_sql=ORDER_SQL,
        )
    )
    run_id = uuid.uuid4()

    outcome = await _runner(llm, executor, catalog, settings, session_factory).run(
        QUESTION,
        user,
        request_id="req_multi_guard",
        agent_run_id=run_id,
        data_source_id=source.id,
    )

    assert outcome.status == "success"
    audits = await _audits(session_factory, run_id)
    assert {row.status for row in audits} == {"allowed", "blocked"}
    blocked = next(row for row in audits if row.status == "blocked")
    assert "DELETE" in blocked.sql_text.upper()
