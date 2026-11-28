"""Load role-based RLS and column-masking policies from PostgreSQL metadata."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    ColumnCatalog,
    ColumnMaskPolicy,
    RlsPolicy,
    Role,
    TableCatalog,
)
from app.sql.masking import MASK_SEVERITY, MaskRule
from app.sql.policies import SecurityFlags, SecurityPolicySet
from app.sql.rls import RlsRule

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


class SecurityPolicyRepository:
    """Loads role flags and policies; no hard-coded admin bypass.

    Enforced flags win over bypass flags (deny-overrides): a user with both an
    operations role and an admin role is still restricted by operations policies.
    """

    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    async def load(
        self,
        roles: list[str],
        data_source_id: uuid.UUID | None,
    ) -> SecurityPolicySet:
        if not roles:
            return SecurityPolicySet()

        async with self._session_factory() as session:
            role_rows = list(
                (await session.execute(select(Role).where(Role.name.in_(roles)))).scalars()
            )
            enforce_rls = any(role.enforce_rls for role in role_rows)
            enforce_masking = any(role.enforce_masking for role in role_rows)
            flags = SecurityFlags(
                enforce_rls=enforce_rls,
                enforce_masking=enforce_masking,
                bypass_rls=any(role.bypass_rls for role in role_rows) and not enforce_rls,
                bypass_masking=any(role.bypass_masking for role in role_rows)
                and not enforce_masking,
            )
            if not enforce_rls and not enforce_masking:
                return SecurityPolicySet(flags=flags)

            rls_rules: list[RlsRule] = []
            if enforce_rls:
                source_filter = (
                    RlsPolicy.data_source_id.is_(None)
                    if data_source_id is None
                    else or_(
                        RlsPolicy.data_source_id == data_source_id,
                        RlsPolicy.data_source_id.is_(None),
                    )
                )
                rows = (
                    await session.execute(
                        select(RlsPolicy.table_name, RlsPolicy.filter_expression)
                        .join(Role, Role.id == RlsPolicy.role_id)
                        .where(
                            Role.name.in_(roles),
                            RlsPolicy.enabled.is_(True),
                            source_filter,
                        )
                    )
                ).all()
                rules = {(table.lower(), expression) for table, expression in rows}
                rls_rules = [
                    RlsRule(table_name=table, filter_expression=expression)
                    for table, expression in sorted(rules)
                ]

            mask_rules: list[MaskRule] = []
            pii_columns: set[tuple[str, str]] = set()
            if enforce_masking:
                rows = (
                    await session.execute(
                        select(
                            TableCatalog.table_name,
                            ColumnCatalog.column_name,
                            ColumnMaskPolicy.mask_type,
                            ColumnMaskPolicy.config,
                        )
                        .join(
                            ColumnCatalog,
                            ColumnCatalog.id == ColumnMaskPolicy.column_id,
                        )
                        .join(TableCatalog, TableCatalog.id == ColumnCatalog.table_id)
                        .join(Role, Role.id == ColumnMaskPolicy.role_id)
                        .where(Role.name.in_(roles))
                    )
                ).all()
                strictest: dict[tuple[str, str], MaskRule] = {}
                for table, column, mask_type, config in rows:
                    key = (table.lower(), column.lower())
                    candidate = MaskRule(
                        table_name=table.lower(),
                        column_name=column.lower(),
                        mask_type=mask_type,
                        config=config or {},
                    )
                    current = strictest.get(key)
                    if current is None or MASK_SEVERITY.get(
                        candidate.mask_type, 0
                    ) > MASK_SEVERITY.get(current.mask_type, 0):
                        strictest[key] = candidate
                mask_rules = [strictest[key] for key in sorted(strictest)]

                pii_query = (
                    select(TableCatalog.table_name, ColumnCatalog.column_name)
                    .select_from(ColumnCatalog)
                    .join(TableCatalog, TableCatalog.id == ColumnCatalog.table_id)
                    .where(ColumnCatalog.is_pii.is_(True))
                )
                if data_source_id is not None:
                    pii_query = pii_query.where(TableCatalog.data_source_id == data_source_id)
                pii_columns = {
                    (table.lower(), column.lower())
                    for table, column in (await session.execute(pii_query)).all()
                }

        return SecurityPolicySet(
            flags=flags,
            rls_rules=tuple(rls_rules),
            mask_rules=tuple(mask_rules),
            pii_columns=frozenset(pii_columns),
        )

    async def rls_rules(
        self,
        roles: list[str],
        data_source_id: uuid.UUID | None,
    ) -> list[RlsRule]:
        return list((await self.load(roles, data_source_id)).rls_rules)

    async def mask_rules(self, roles: list[str]) -> list[MaskRule]:
        return list((await self.load(roles, None)).mask_rules)
