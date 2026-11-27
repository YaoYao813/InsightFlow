"""RLS injection and SQL-level column masking."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import SqlExecutionError
from app.db.models import (
    ColumnCatalog,
    ColumnMaskPolicy,
    DataSource,
    Role,
    TableCatalog,
)
from app.db.repositories.policies import SecurityPolicyRepository
from app.semantic.catalog import SemanticCatalog
from app.sql.executor import ReadOnlyExecutor
from app.sql.masking import MaskRule
from app.sql.rls import RlsRule
from app.tools.registry import ToolContext
from app.tools.sql_execute import SqlExecuteArgs, build_default_registry

OPERATIONS_RLS = [RlsRule("fact_order", "channel_id IN (1, 2, 3)")]


def test_rls_restricts_rows(executor: ReadOnlyExecutor) -> None:
    result = executor.execute(
        "SELECT channel_id, COUNT(*) AS n FROM fact_order GROUP BY 1 ORDER BY 1",
        rls_rules=OPERATIONS_RLS,
    )
    assert result.rows == [[1, 594], [2, 340], [3, 386]]
    assert result.rls_applied is True
    assert "channel_id IN (1, 2, 3)" in result.sql


def test_rls_cannot_be_bypassed_by_cte(executor: ReadOnlyExecutor) -> None:
    result = executor.execute(
        "WITH c AS (SELECT * FROM fact_order) "
        "SELECT channel_id, COUNT(*) AS n FROM c GROUP BY 1 ORDER BY 1",
        rls_rules=OPERATIONS_RLS,
    )
    assert result.rows == [[1, 594], [2, 340], [3, 386]]


def test_rls_cannot_be_bypassed_by_subquery(executor: ReadOnlyExecutor) -> None:
    result = executor.execute(
        "SELECT channel_id, n FROM ("
        "SELECT channel_id, COUNT(*) AS n FROM fact_order GROUP BY channel_id"
        ") x ORDER BY channel_id",
        rls_rules=OPERATIONS_RLS,
    )
    assert [row[0] for row in result.rows] == [1, 2, 3]


def test_rls_preserves_aliases(executor: ReadOnlyExecutor) -> None:
    result = executor.execute(
        "SELECT o.channel_id, COUNT(*) AS n FROM fact_order o "
        "GROUP BY o.channel_id ORDER BY o.channel_id",
        rls_rules=OPERATIONS_RLS,
    )
    assert [row[0] for row in result.rows] == [1, 2, 3]


def test_multiple_rls_rules_are_anded(executor: ReadOnlyExecutor) -> None:
    rules = [
        RlsRule("fact_order", "channel_id IN (1, 2)"),
        RlsRule("fact_order", "channel_id <> 2"),
    ]
    result = executor.execute(
        "SELECT DISTINCT channel_id FROM fact_order ORDER BY channel_id",
        rls_rules=rules,
    )
    assert result.rows == [[1]]


def test_invalid_rls_policy_fails_closed(executor: ReadOnlyExecutor) -> None:
    with pytest.raises(SqlExecutionError):
        executor.execute(
            "SELECT COUNT(*) FROM fact_order",
            rls_rules=[RlsRule("fact_order", "SELECT 1")],
        )
    with pytest.raises(SqlExecutionError):
        executor.execute(
            "SELECT COUNT(*) FROM fact_order",
            rls_rules=[RlsRule("fact_order", "1=1; DROP TABLE fact_order")],
        )


def test_masking_full_and_alias(executor: ReadOnlyExecutor) -> None:
    rule = MaskRule("dim_user", "email_masked", "full")
    result = executor.execute(
        "SELECT email_masked FROM dim_user ORDER BY user_id LIMIT 3",
        mask_rules=[rule],
    )
    assert result.rows == [["***"], ["***"], ["***"]]
    assert result.masked is True
    assert "'***'" in result.sql

    aliased = executor.execute(
        "SELECT u.email_masked AS email FROM dim_user u ORDER BY u.user_id LIMIT 1",
        mask_rules=[rule],
    )
    assert aliased.columns[0].name == "email"
    assert aliased.rows == [["***"]]


def test_masking_partial_and_hash(executor: ReadOnlyExecutor) -> None:
    partial = executor.execute(
        "SELECT email_masked FROM dim_user ORDER BY user_id LIMIT 1",
        mask_rules=[MaskRule("dim_user", "email_masked", "partial", {"prefix": 1, "suffix": 4})],
    )
    value = partial.rows[0][0]
    assert "****" in value
    assert value.startswith("u")
    assert value.endswith(".com")

    hashed = executor.execute(
        "SELECT email_masked FROM dim_user ORDER BY user_id LIMIT 1",
        mask_rules=[MaskRule("dim_user", "email_masked", "hash")],
    )
    assert len(hashed.rows[0][0]) == 12


def test_masking_inside_aggregate(executor: ReadOnlyExecutor) -> None:
    result = executor.execute(
        "SELECT MAX(email_masked) AS email FROM dim_user",
        mask_rules=[MaskRule("dim_user", "email_masked", "full")],
    )
    assert result.rows == [["***"]]


def test_select_star_is_blocked_when_masking_applies(
    executor: ReadOnlyExecutor,
) -> None:
    with pytest.raises(SqlExecutionError, match="SELECT \\*"):
        executor.execute(
            "SELECT * FROM dim_user LIMIT 2",
            mask_rules=[MaskRule("dim_user", "email_masked", "full")],
        )


async def test_policy_repository_and_tool_enforce_rls(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    seeded_session: AsyncSession,
    session_factory,  # noqa: ANN001
) -> None:
    source = (
        await seeded_session.execute(select(DataSource).where(DataSource.name == "local_duckdb"))
    ).scalar_one()
    operations_role = (
        await seeded_session.execute(select(Role).where(Role.name == "operations"))
    ).scalar_one()
    repository = SecurityPolicyRepository(session_factory)

    rls_rules = await repository.rls_rules(["operations"], source.id)
    assert {rule.table_name for rule in rls_rules} == {
        "fact_order",
        "fact_order_item",
        "fact_refund",
        "dim_channel",
    }
    assert await repository.rls_rules(["finance"], source.id) == []
    assert await repository.rls_rules(["admin"], source.id) == []

    column = (
        await seeded_session.execute(
            select(ColumnCatalog)
            .join(TableCatalog, TableCatalog.id == ColumnCatalog.table_id)
            .where(
                TableCatalog.table_name == "dim_user",
                ColumnCatalog.column_name == "email_masked",
            )
        )
    ).scalar_one()
    seeded_session.add(
        ColumnMaskPolicy(
            role_id=operations_role.id,
            column_id=column.id,
            mask_type="partial",
            config={"prefix": 1, "suffix": 4},
        )
    )
    await seeded_session.commit()
    mask_rules = await repository.mask_rules(["operations"])
    assert len(mask_rules) == 1

    context = ToolContext(
        request_id="req_rls",
        user_id=uuid.uuid4(),
        username="olivia",
        roles=["operations"],
        scopes=["chat:ask", "metric:read", "schema:read"],
        data_source_id=source.id,
    )
    registry = build_default_registry(executor, None, catalog, policy_provider=repository)
    result = await registry.invoke(
        "sql_execute", SqlExecuteArgs(sql="SELECT COUNT(*) AS n FROM fact_order"), context
    )
    assert result.rows == [[1320]]
    assert result.rls_applied is True

    masked = await registry.invoke(
        "sql_execute",
        SqlExecuteArgs(sql="SELECT email_masked FROM dim_user ORDER BY user_id LIMIT 1"),
        context,
    )
    assert masked.rows[0][0] == "u****.com"
    assert masked.masked is True

    admin = ToolContext(
        request_id="req_admin",
        user_id=uuid.uuid4(),
        username="admin",
        roles=["admin"],
        scopes=["admin:*"],
        data_source_id=source.id,
    )
    unrestricted = await registry.invoke(
        "sql_execute", SqlExecuteArgs(sql="SELECT COUNT(*) AS n FROM fact_order"), admin
    )
    assert unrestricted.rows == [[1800]]
