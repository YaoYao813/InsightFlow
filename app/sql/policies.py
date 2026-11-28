"""Build guard policies from the semantic warehouse schema."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from app.core.config import get_settings
from app.semantic.loader import load_bundle
from app.semantic.models import WarehouseSchema
from app.sql.guard import GuardPolicy
from app.sql.masking import MaskRule
from app.sql.rls import RlsRule


@dataclass(frozen=True)
class SecurityFlags:
    enforce_rls: bool = False
    enforce_masking: bool = False
    bypass_rls: bool = False
    bypass_masking: bool = False


@dataclass(frozen=True)
class SecurityPolicySet:
    flags: SecurityFlags = field(default_factory=SecurityFlags)
    rls_rules: tuple[RlsRule, ...] = ()
    mask_rules: tuple[MaskRule, ...] = ()
    pii_columns: frozenset[tuple[str, str]] = frozenset()


class SecurityPolicyProvider(Protocol):
    """Loads role-scoped RLS/masking rules from the metadata layer."""

    async def load(
        self, roles: list[str], data_source_id: uuid.UUID | None
    ) -> SecurityPolicySet: ...

    async def rls_rules(
        self, roles: list[str], data_source_id: uuid.UUID | None
    ) -> list[RlsRule]: ...

    async def mask_rules(self, roles: list[str]) -> list[MaskRule]: ...


def build_guard_policy(
    schema: WarehouseSchema,
    *,
    max_rows: int = 1000,
) -> GuardPolicy:
    """Derive allowed tables/columns from the semantic schema (single truth)."""
    tables: set[str] = set()
    columns: dict[str, frozenset[str]] = {}
    for table_name, table in schema.tables.items():
        normalized = table_name.lower()
        if not table.allowed:
            continue
        tables.add(normalized)
        columns[normalized] = frozenset(
            column_name.lower() for column_name, column in table.columns.items() if column.allowed
        )
    return GuardPolicy(
        allowed_tables=frozenset(tables),
        allowed_columns=columns,
        max_rows=max_rows,
        dialect=schema.data_source.dialect,
    )


@lru_cache(maxsize=4)
def get_default_guard_policy(
    semantic_dir: Path | None = None,
    max_rows: int | None = None,
) -> GuardPolicy:
    """Load the repository semantic layer once and build its guard policy."""
    settings = get_settings()
    bundle = load_bundle(semantic_dir or settings.semantic_dir)
    return build_guard_policy(
        bundle.warehouse,
        max_rows=max_rows or settings.query_max_rows,
    )
