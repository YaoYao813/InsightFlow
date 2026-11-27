"""Every query and every rejection must be audited."""

from __future__ import annotations

import pytest

from app.core.errors import QueryTimeoutError, SqlGuardError
from app.data.audit import QueryAuditRepository, sql_hash
from app.sql.executor import ReadOnlyExecutor
from app.tools.registry import ToolContext
from app.tools.sql_execute import SqlExecuteArgs, SqlExecuteTool


@pytest.fixture
def audit_repository(session_factory):  # noqa: ANN001, ANN201
    return QueryAuditRepository(session_factory)


@pytest.fixture
def context() -> ToolContext:
    return ToolContext(request_id="req_audit_test", username="admin", scopes=["admin:*"])


async def test_allowed_query_is_audited(
    executor: ReadOnlyExecutor,
    audit_repository: QueryAuditRepository,
    context: ToolContext,
) -> None:
    tool = SqlExecuteTool(executor, audit_repository)
    result = await tool.run(
        SqlExecuteArgs(sql="SELECT SUM(pay_amount) AS gmv FROM fact_order"), context
    )
    assert result.audit_id is not None
    audits = await audit_repository.list_recent(limit=5)
    assert len(audits) == 1
    audit = audits[0]
    assert audit.status == "allowed"
    assert audit.row_count == 1
    assert audit.tables == ["fact_order"]
    assert audit.sql_hash == sql_hash(audit.sql_text)
    assert len(audit.sql_hash) == 64
    assert audit.result_preview is not None


async def test_blocked_query_is_audited(
    executor: ReadOnlyExecutor,
    audit_repository: QueryAuditRepository,
    context: ToolContext,
) -> None:
    tool = SqlExecuteTool(executor, audit_repository)
    with pytest.raises(SqlGuardError):
        await tool.run(SqlExecuteArgs(sql="DELETE FROM fact_order"), context)

    blocked = await audit_repository.find_by_status("blocked")
    assert len(blocked) == 1
    assert blocked[0].status == "blocked"
    assert "SELECT/WITH" in (blocked[0].block_reason or "")


async def test_timeout_is_audited(
    audit_repository: QueryAuditRepository,
    guard_policy,  # noqa: ANN001
    warehouse_path,  # noqa: ANN001
    context: ToolContext,
) -> None:
    executor = ReadOnlyExecutor(warehouse_path, guard_policy, timeout_ms=50)
    tool = SqlExecuteTool(executor, audit_repository)
    with pytest.raises(QueryTimeoutError):
        await tool.run(
            SqlExecuteArgs(
                sql=(
                    "SELECT COUNT(*) FROM fact_order a CROSS JOIN fact_order b "
                    "CROSS JOIN fact_order c CROSS JOIN fact_order d"
                )
            ),
            context,
        )
    timeouts = await audit_repository.find_by_status("timeout")
    assert len(timeouts) == 1


async def test_audit_repository_is_append_only(
    audit_repository: QueryAuditRepository,
) -> None:
    assert not hasattr(audit_repository, "update")
    assert not hasattr(audit_repository, "delete")
    assert not hasattr(audit_repository, "remove")
