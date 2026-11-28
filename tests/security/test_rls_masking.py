"""RLS injection and SQL-level column masking."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import PermissionDeniedError, SqlExecutionError
from app.data.audit import QueryAuditRepository
from app.db.models import (
    AppUser,
    ColumnCatalog,
    ColumnMaskPolicy,
    DataSource,
    RlsPolicy,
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
        "dim_date",
        "dim_user",
        "dim_product",
        "fact_seckill_event",
        "fact_inventory_snapshot",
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
    assert {rule.column_name for rule in mask_rules} == {
        "email_masked",
        "phone_masked",
    }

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


async def test_missing_rls_coverage_denies_and_audits(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    seeded_session: AsyncSession,
    session_factory,  # noqa: ANN001
) -> None:
    operations_role = (
        await seeded_session.execute(select(Role).where(Role.name == "operations"))
    ).scalar_one()
    source = (
        await seeded_session.execute(select(DataSource).where(DataSource.name == "local_duckdb"))
    ).scalar_one()
    user = (
        await seeded_session.execute(select(AppUser).where(AppUser.username == "olivia"))
    ).scalar_one()
    policy = (
        await seeded_session.execute(
            select(RlsPolicy).where(
                RlsPolicy.role_id == operations_role.id,
                RlsPolicy.data_source_id == source.id,
                RlsPolicy.table_name == "fact_order",
            )
        )
    ).scalar_one()
    await seeded_session.delete(policy)
    await seeded_session.commit()

    repository = SecurityPolicyRepository(session_factory)
    audit_repository = QueryAuditRepository(session_factory)
    registry = build_default_registry(
        executor, audit_repository, catalog, policy_provider=repository
    )
    context = ToolContext(
        request_id="req_missing_rls",
        user_id=user.id,
        username="olivia",
        roles=["operations"],
        scopes=["chat:ask", "metric:read", "schema:read"],
        data_source_id=source.id,
    )
    with pytest.raises(PermissionDeniedError, match="coverage missing"):
        await registry.invoke(
            "sql_execute",
            SqlExecuteArgs(sql="SELECT COUNT(*) AS n FROM fact_order"),
            context,
        )
    blocked = await audit_repository.find_by_status("blocked")
    assert blocked
    assert "coverage missing" in (blocked[0].block_reason or "")


async def test_unmasked_pii_column_is_denied(
    executor: ReadOnlyExecutor,
    catalog: SemanticCatalog,
    seeded_session: AsyncSession,
    session_factory,  # noqa: ANN001
) -> None:
    operations_role = (
        await seeded_session.execute(select(Role).where(Role.name == "operations"))
    ).scalar_one()
    source = (
        await seeded_session.execute(select(DataSource).where(DataSource.name == "local_duckdb"))
    ).scalar_one()
    user = (
        await seeded_session.execute(select(AppUser).where(AppUser.username == "olivia"))
    ).scalar_one()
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
    policy = (
        await seeded_session.execute(
            select(ColumnMaskPolicy).where(
                ColumnMaskPolicy.role_id == operations_role.id,
                ColumnMaskPolicy.column_id == column.id,
            )
        )
    ).scalar_one()
    await seeded_session.delete(policy)
    await seeded_session.commit()

    repository = SecurityPolicyRepository(session_factory)
    registry = build_default_registry(executor, None, catalog, policy_provider=repository)
    context = ToolContext(
        request_id="req_unmasked_pii",
        user_id=user.id,
        username="olivia",
        roles=["operations"],
        scopes=["chat:ask", "metric:read", "schema:read"],
        data_source_id=source.id,
    )
    with pytest.raises(PermissionDeniedError, match="no masking policy"):
        await registry.invoke(
            "sql_execute",
            SqlExecuteArgs(sql="SELECT email_masked FROM dim_user LIMIT 1"),
            context,
        )


async def test_multiple_roles_use_strictest_masking_and_enforcement(
    executor: ReadOnlyExecutor,
    seeded_session: AsyncSession,
    session_factory,  # noqa: ANN001
) -> None:
    source = (
        await seeded_session.execute(select(DataSource).where(DataSource.name == "local_duckdb"))
    ).scalar_one()
    finance = (
        await seeded_session.execute(select(Role).where(Role.name == "finance"))
    ).scalar_one()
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
    finance.enforce_masking = True
    seeded_session.add(
        ColumnMaskPolicy(
            role_id=finance.id,
            column_id=column.id,
            mask_type="full",
            config={},
        )
    )
    await seeded_session.commit()

    repository = SecurityPolicyRepository(session_factory)
    policy_set = await repository.load(["operations", "finance"], source.id)
    assert policy_set.flags.enforce_masking is True
    assert policy_set.flags.bypass_masking is False
    email_rules = [rule for rule in policy_set.mask_rules if rule.column_name == "email_masked"]
    assert [rule.mask_type for rule in email_rules] == ["full"]

    admin_and_ops = await repository.load(["admin", "operations"], source.id)
    assert admin_and_ops.flags.enforce_rls is True
    assert admin_and_ops.flags.bypass_rls is False

    result = executor.execute(
        "SELECT email_masked FROM dim_user ORDER BY user_id LIMIT 1",
        rls_rules=policy_set.rls_rules,
        mask_rules=policy_set.mask_rules,
        require_rls_coverage=True,
        required_pii=policy_set.pii_columns,
    )
    assert result.rows == [["***"]]


async def test_admin_masking_is_explicit_not_hard_coded(
    executor: ReadOnlyExecutor,
    seeded_session: AsyncSession,
    session_factory,  # noqa: ANN001
) -> None:
    source = (
        await seeded_session.execute(select(DataSource).where(DataSource.name == "local_duckdb"))
    ).scalar_one()
    admin = (await seeded_session.execute(select(Role).where(Role.name == "admin"))).scalar_one()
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
    admin.enforce_masking = True
    admin.bypass_masking = True  # enforce flags win (deny-overrides)
    seeded_session.add(
        ColumnMaskPolicy(
            role_id=admin.id,
            column_id=column.id,
            mask_type="full",
            config={},
        )
    )
    await seeded_session.commit()

    repository = SecurityPolicyRepository(session_factory)
    policy_set = await repository.load(["admin"], source.id)
    assert policy_set.flags.enforce_masking is True
    assert policy_set.flags.bypass_masking is False

    result = executor.execute(
        "SELECT email_masked FROM dim_user ORDER BY user_id LIMIT 1",
        mask_rules=policy_set.mask_rules,
        required_pii=policy_set.pii_columns,
    )
    assert result.rows == [["***"]]
