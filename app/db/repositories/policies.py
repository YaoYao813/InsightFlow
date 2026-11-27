"""Load role-based RLS and column-masking policies from PostgreSQL metadata."""

from __future__ import annotations

import json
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
from app.sql.masking import MaskRule
from app.sql.rls import RlsRule

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


class SecurityPolicyRepository:
    """Read-only policy repository; admin bypasses RLS and masking."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    async def rls_rules(
        self,
        roles: list[str],
        data_source_id: uuid.UUID | None,
    ) -> list[RlsRule]:
        if not roles or "admin" in roles:
            return []
        source_filter = (
            RlsPolicy.data_source_id.is_(None)
            if data_source_id is None
            else or_(
                RlsPolicy.data_source_id == data_source_id,
                RlsPolicy.data_source_id.is_(None),
            )
        )
        async with self._session_factory() as session:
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
        return [
            RlsRule(table_name=table, filter_expression=expression)
            for table, expression in sorted(rules)
        ]

    async def mask_rules(self, roles: list[str]) -> list[MaskRule]:
        if not roles or "admin" in roles:
            return []
        async with self._session_factory() as session:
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
        rules: dict[tuple[str, str, str, str], MaskRule] = {}
        for table, column, mask_type, config in rows:
            key = (
                table.lower(),
                column.lower(),
                mask_type,
                json.dumps(config or {}, sort_keys=True, default=str),
            )
            rules[key] = MaskRule(
                table_name=table.lower(),
                column_name=column.lower(),
                mask_type=mask_type,
                config=config or {},
            )
        return [rules[key] for key in sorted(rules)]
