"""Compose the agent stack from settings."""

from __future__ import annotations

from app.agents.auto import AutoAgentRunner
from app.agents.base import AgentRunner
from app.agents.multi import MultiAgentRunner
from app.agents.single import SingleAgentRunner, ToolTraceRecorder
from app.core.config import Settings
from app.data.audit import QueryAuditRepository
from app.db.repositories.policies import SecurityPolicyRepository
from app.db.session import get_sessionmaker
from app.llm.factory import build_llm_client
from app.llm.models import LlmClient
from app.semantic.catalog import get_catalog
from app.sql.executor import ReadOnlyExecutor
from app.sql.policies import get_default_guard_policy
from app.tools.sql_execute import build_default_registry


def build_agent_runner(
    settings: Settings,
    *,
    llm: LlmClient | None = None,
    trace_recorder: ToolTraceRecorder | None = None,
) -> AgentRunner:
    """Build one runner per app; the runner is stateless per request."""
    catalog = get_catalog(settings.semantic_dir)
    policy = get_default_guard_policy(settings.semantic_dir, settings.query_max_rows)
    executor = ReadOnlyExecutor(
        settings.duckdb_path,
        policy,
        timeout_ms=settings.query_timeout_ms,
    )
    session_factory = get_sessionmaker(settings)
    audit_repository = QueryAuditRepository(session_factory)
    security_policies = SecurityPolicyRepository(session_factory)
    tools = build_default_registry(
        executor, audit_repository, catalog, policy_provider=security_policies
    )
    single = SingleAgentRunner(
        llm=llm or build_llm_client(settings),
        catalog=catalog,
        executor=executor,
        tools=tools,
        settings=settings,
        trace_recorder=trace_recorder,
    )
    if settings.agent_mode == "single":
        return single
    multi = MultiAgentRunner(single)
    if settings.agent_mode == "multi":
        return multi
    return AutoAgentRunner(single, multi)
