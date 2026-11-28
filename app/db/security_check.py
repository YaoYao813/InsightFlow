"""Fail-closed security policy coverage checks.

Usage:
    python -m app.db.security_check
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import SqlExecutionError
from app.db.models import (
    ColumnCatalog,
    ColumnMaskPolicy,
    DataSource,
    RlsPolicy,
    Role,
    RoleDataSource,
    TableCatalog,
)
from app.db.session import dispose_engine, get_sessionmaker
from app.semantic.loader import load_validated_bundle
from app.sql.rls import validate_rls_expression


async def collect_security_issues(
    session: AsyncSession,
    allowed_tables: set[str],
) -> list[str]:
    """Return coverage/validation issues for all enforced role grants."""
    issues: list[str] = []
    role_rows = list((await session.execute(select(Role))).scalars())
    roles_by_id = {role.id: role for role in role_rows}

    grants = (
        await session.execute(
            select(RoleDataSource, DataSource)
            .join(DataSource, DataSource.id == RoleDataSource.data_source_id)
            .where(
                RoleDataSource.can_query.is_(True),
                DataSource.status == "active",
            )
        )
    ).all()

    for grant, source in grants:
        role = roles_by_id.get(grant.role_id)
        if role is None:
            issues.append(f"role_data_source references unknown role {grant.role_id}")
            continue

        if role.enforce_rls:
            source_filter = or_(
                RlsPolicy.data_source_id == source.id,
                RlsPolicy.data_source_id.is_(None),
            )
            policies = (
                await session.execute(
                    select(RlsPolicy).where(
                        RlsPolicy.role_id == role.id,
                        RlsPolicy.enabled.is_(True),
                        source_filter,
                    )
                )
            ).scalars()
            policy_list = list(policies)
            covered = {policy.table_name.lower() for policy in policy_list}
            for missing in sorted(allowed_tables - covered):
                issues.append(f"role {role.name} / source {source.name}: RLS missing for {missing}")
            for policy in policy_list:
                try:
                    validate_rls_expression(policy.filter_expression, source.dialect)
                except SqlExecutionError as exc:
                    issues.append(
                        f"role {role.name} / source {source.name}: "
                        f"invalid RLS on {policy.table_name}: {exc.message}"
                    )

        if role.enforce_masking:
            pii_columns = {
                (table.lower(), column.lower())
                for table, column in (
                    await session.execute(
                        select(TableCatalog.table_name, ColumnCatalog.column_name)
                        .select_from(ColumnCatalog)
                        .join(TableCatalog, TableCatalog.id == ColumnCatalog.table_id)
                        .where(
                            TableCatalog.data_source_id == source.id,
                            ColumnCatalog.is_pii.is_(True),
                        )
                    )
                ).all()
            }
            masked_columns = {
                (table.lower(), column.lower())
                for table, column in (
                    await session.execute(
                        select(TableCatalog.table_name, ColumnCatalog.column_name)
                        .select_from(ColumnMaskPolicy)
                        .join(
                            ColumnCatalog,
                            ColumnCatalog.id == ColumnMaskPolicy.column_id,
                        )
                        .join(TableCatalog, TableCatalog.id == ColumnCatalog.table_id)
                        .where(
                            ColumnMaskPolicy.role_id == role.id,
                            TableCatalog.data_source_id == source.id,
                        )
                    )
                ).all()
            }
            for table, column in sorted(pii_columns - masked_columns):
                issues.append(
                    f"role {role.name} / source {source.name}: "
                    f"PII column {table}.{column} has no mask policy"
                )
    return issues


async def _run() -> list[str]:
    settings = get_settings()
    bundle = load_validated_bundle(settings.semantic_dir)
    allowed_tables = {
        name.lower() for name, table in bundle.warehouse.tables.items() if table.allowed
    }
    factory = get_sessionmaker(settings)
    try:
        async with factory() as session:
            return await collect_security_issues(session, allowed_tables)
    finally:
        await dispose_engine()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check security policy coverage")
    parser.parse_args(argv)
    try:
        issues = asyncio.run(_run())
    except Exception as exc:  # noqa: BLE001 - CLI must report, not traceback
        print(f"security check failed: {exc}", file=sys.stderr)
        return 2
    if issues:
        print("Security policy issues:", file=sys.stderr)
        for issue in issues:
            print(f"  - {issue}", file=sys.stderr)
        return 1
    print("Security policy coverage OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
