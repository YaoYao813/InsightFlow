"""Only admin scope may invoke the raw SQL execution tool."""

from __future__ import annotations

import pytest

from app.core.errors import PermissionDeniedError
from app.sql.executor import ReadOnlyExecutor
from app.tools.registry import ToolContext
from app.tools.sql_execute import SqlExecuteArgs, build_default_registry


async def test_non_admin_scope_cannot_execute(executor: ReadOnlyExecutor) -> None:
    registry = build_default_registry(executor)
    context = ToolContext(
        request_id="req_test",
        username="olivia",
        roles=["operations"],
        scopes=["chat:ask", "metric:read"],
    )
    with pytest.raises(PermissionDeniedError):
        await registry.invoke(
            "sql_execute", SqlExecuteArgs(sql="SELECT COUNT(*) FROM fact_order"), context
        )


async def test_admin_scope_can_execute(executor: ReadOnlyExecutor) -> None:
    registry = build_default_registry(executor)
    context = ToolContext(
        request_id="req_test",
        username="admin",
        roles=["admin"],
        scopes=["admin:*"],
    )
    result = await registry.invoke(
        "sql_execute", SqlExecuteArgs(sql="SELECT COUNT(*) FROM fact_order"), context
    )
    assert result.row_count == 1


async def test_registry_rejects_unknown_tool(executor: ReadOnlyExecutor) -> None:
    registry = build_default_registry(executor)
    from app.core.errors import ToolError

    with pytest.raises(ToolError, match="unknown tool"):
        await registry.invoke("nope", SqlExecuteArgs(sql="SELECT 1"), ToolContext(request_id="req"))
