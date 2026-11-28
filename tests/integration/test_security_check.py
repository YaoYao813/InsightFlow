"""Security policy coverage CLI/function."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    ColumnCatalog,
    ColumnMaskPolicy,
    DataSource,
    RlsPolicy,
    Role,
    TableCatalog,
)
from app.db.security_check import collect_security_issues
from app.semantic.models import SemanticBundle


def _allowed_tables(bundle: SemanticBundle) -> set[str]:
    return {name.lower() for name, table in bundle.warehouse.tables.items() if table.allowed}


async def test_seeded_policies_cover_all_tables(
    seeded_session: AsyncSession,
    semantic_bundle: SemanticBundle,
) -> None:
    issues = await collect_security_issues(seeded_session, _allowed_tables(semantic_bundle))
    assert issues == []


async def test_missing_rls_policy_is_reported(
    seeded_session: AsyncSession,
    semantic_bundle: SemanticBundle,
) -> None:
    operations = (
        await seeded_session.execute(select(Role).where(Role.name == "operations"))
    ).scalar_one()
    source = (
        await seeded_session.execute(select(DataSource).where(DataSource.name == "local_duckdb"))
    ).scalar_one()
    policy = (
        await seeded_session.execute(
            select(RlsPolicy).where(
                RlsPolicy.role_id == operations.id,
                RlsPolicy.data_source_id == source.id,
                RlsPolicy.table_name == "fact_order",
            )
        )
    ).scalar_one()
    await seeded_session.delete(policy)
    await seeded_session.commit()

    issues = await collect_security_issues(seeded_session, _allowed_tables(semantic_bundle))
    assert any("RLS missing for fact_order" in issue for issue in issues)


async def test_missing_mask_policy_is_reported(
    seeded_session: AsyncSession,
    semantic_bundle: SemanticBundle,
) -> None:
    operations = (
        await seeded_session.execute(select(Role).where(Role.name == "operations"))
    ).scalar_one()
    source = (
        await seeded_session.execute(select(DataSource).where(DataSource.name == "local_duckdb"))
    ).scalar_one()
    column = (
        await seeded_session.execute(
            select(ColumnCatalog)
            .join(TableCatalog, TableCatalog.id == ColumnCatalog.table_id)
            .where(
                TableCatalog.data_source_id == source.id,
                TableCatalog.table_name == "dim_user",
                ColumnCatalog.column_name == "email_masked",
            )
        )
    ).scalar_one()
    policy = (
        await seeded_session.execute(
            select(ColumnMaskPolicy).where(
                ColumnMaskPolicy.role_id == operations.id,
                ColumnMaskPolicy.column_id == column.id,
            )
        )
    ).scalar_one()
    await seeded_session.delete(policy)
    await seeded_session.commit()

    issues = await collect_security_issues(seeded_session, _allowed_tables(semantic_bundle))
    assert any("email_masked has no mask policy" in issue for issue in issues)
