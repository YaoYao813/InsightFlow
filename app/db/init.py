"""Initialize PostgreSQL metadata: tables (dev), built-in roles, seed users/sources.

Usage:
    python -m app.db.init                # create tables (dev) + seed
    python -m app.db.init --seed-only    # seed only; migrations own the schema
"""

from __future__ import annotations

import argparse
import asyncio
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import get_logger, setup_logging
from app.core.security import hash_password
from app.db.models import (
    AppUser,
    Base,
    ColumnCatalog,
    ColumnMaskPolicy,
    DataSource,
    MemoryItem,
    RlsPolicy,
    Role,
    RoleDataSource,
    TableCatalog,
    UserRole,
)
from app.db.session import dispose_engine, get_engine, get_sessionmaker

logger = get_logger(__name__)


@dataclass
class SeedResult:
    """Counts plus one-time demo credentials (never logged)."""

    counts: dict[str, int] = field(default_factory=dict)
    generated_credentials: list[tuple[str, str]] = field(default_factory=list)


BUILTIN_ROLES: dict[str, dict] = {
    "admin": {
        "description": "全部权限，含审计/评测/记忆审批",
        "scopes": ["admin:*"],
        "bypass_rls": True,
        "bypass_masking": True,
    },
    "finance": {
        "description": "财务指标与审计查看",
        "scopes": ["chat:ask", "metric:read", "schema:read", "audit:read"],
    },
    "operations": {
        "description": "运营指标问数",
        "scopes": ["chat:ask", "metric:read", "schema:read"],
        "enforce_rls": True,
        "enforce_masking": True,
    },
    "analyst": {
        "description": "分析师，可跑评测",
        "scopes": ["chat:ask", "metric:read", "schema:read", "eval:run"],
    },
    "viewer": {
        "description": "只读指标，不能问数",
        "scopes": ["metric:read"],
    },
}

SEED_USERS: list[tuple[str, str, list[str]]] = [
    ("admin", "Administrator", ["admin"]),
    ("alice", "Alice (Finance)", ["finance"]),
    ("olivia", "Olivia (Operations)", ["operations"]),
    ("andy", "Andy (Analyst)", ["analyst"]),
    ("vera", "Vera (Viewer)", ["viewer"]),
]


async def seed(
    session: AsyncSession,
    *,
    demo_password: str | None = None,
    include_demo_users: bool = True,
) -> SeedResult:
    """Idempotently seed roles, demo users and the local DuckDB data source.

    Demo users get a password hash. Without an explicit demo password a random
    one is generated and returned once (never logged).
    """
    created = {
        "roles": 0,
        "users": 0,
        "user_roles": 0,
        "data_sources": 0,
        "rls_policies": 0,
        "column_masks": 0,
        "role_data_sources": 0,
        "memory_items": 0,
    }
    result = SeedResult(counts=created)

    role_by_name: dict[str, Role] = {}
    for name, spec in BUILTIN_ROLES.items():
        role = (await session.execute(select(Role).where(Role.name == name))).scalar_one_or_none()
        if role is None:
            role = Role(name=name, description=spec["description"], scopes=spec["scopes"])
            session.add(role)
            await session.flush()
            created["roles"] += 1
        else:
            role.description = spec["description"]
            role.scopes = spec["scopes"]
        role.enforce_rls = bool(spec.get("enforce_rls", False))
        role.enforce_masking = bool(spec.get("enforce_masking", False))
        role.bypass_rls = bool(spec.get("bypass_rls", False))
        role.bypass_masking = bool(spec.get("bypass_masking", False))
        role_by_name[name] = role

    user_by_name: dict[str, AppUser] = {}
    for username, display_name, role_names in SEED_USERS:
        if not include_demo_users and username != "admin":
            continue
        user = (
            await session.execute(select(AppUser).where(AppUser.username == username))
        ).scalar_one_or_none()
        if user is None:
            user = AppUser(username=username, display_name=display_name, status="active")
            session.add(user)
            await session.flush()
            created["users"] += 1
        user_by_name[username] = user
        if not user.password_hash:
            password = demo_password or secrets.token_urlsafe(9)
            user.password_hash = hash_password(password)
            result.generated_credentials.append((username, password))
        for role_name in role_names:
            role = role_by_name[role_name]
            link = (
                await session.execute(
                    select(UserRole).where(UserRole.user_id == user.id, UserRole.role_id == role.id)
                )
            ).scalar_one_or_none()
            if link is None:
                session.add(UserRole(user_id=user.id, role_id=role.id))
                created["user_roles"] += 1

    source = (
        await session.execute(select(DataSource).where(DataSource.name == "local_duckdb"))
    ).scalar_one_or_none()
    if source is None:
        source = DataSource(
            name="local_duckdb",
            type="duckdb",
            dialect="duckdb",
            connection_secret_ref="env:DUCKDB_PATH",
            is_read_only=True,
            status="active",
        )
        session.add(source)
        created["data_sources"] += 1
    await session.flush()

    created["rls_policies"] = await _seed_operations_rls(
        session, role_by_name["operations"], source.id
    )
    created["column_masks"] = await _seed_operations_masks(session, role_by_name["operations"])
    created["role_data_sources"] = await _seed_role_data_sources(session, role_by_name, source.id)
    if include_demo_users:
        created["memory_items"] = await _seed_demo_memories(
            session, user_by_name["admin"], user_by_name["alice"]
        )

    await session.commit()
    return result


async def _seed_demo_memories(
    session: AsyncSession,
    admin: AppUser,
    alice: AppUser,
) -> int:
    """L3 organization rule + L2 user preference, already approved."""
    seeds = [
        {
            "scope": "org",
            "owner_user_id": None,
            "org_id": "default",
            "memory_type": "metric_rule",
            "content": "退款率按退款时间归属；GMV 排除取消订单。",
        },
        {
            "scope": "user",
            "owner_user_id": alice.id,
            "org_id": None,
            "memory_type": "preference",
            "content": "用户偏好按渠道维度进行经营分析。",
        },
    ]
    created = 0
    for seed_data in seeds:
        existing = (
            await session.execute(
                select(MemoryItem).where(
                    MemoryItem.scope == seed_data["scope"],
                    MemoryItem.owner_user_id == seed_data["owner_user_id"],
                    MemoryItem.content == seed_data["content"],
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                MemoryItem(
                    **seed_data,
                    source="seed",
                    confidence=1,
                    status="active",
                    approved_by=admin.id,
                    approved_at=datetime.now(UTC),
                )
            )
            created += 1
    return created


async def _seed_role_data_sources(
    session: AsyncSession,
    roles: dict[str, Role],
    data_source_id,
) -> int:
    """Explicitly grant the local data source to every built-in role."""
    created = 0
    for role in roles.values():
        grant = (
            await session.execute(
                select(RoleDataSource).where(
                    RoleDataSource.role_id == role.id,
                    RoleDataSource.data_source_id == data_source_id,
                )
            )
        ).scalar_one_or_none()
        if grant is None:
            session.add(
                RoleDataSource(
                    role_id=role.id,
                    data_source_id=data_source_id,
                    can_query=True,
                )
            )
            created += 1
        else:
            grant.can_query = True
    return created


async def _seed_operations_masks(session: AsyncSession, role: Role) -> int:
    """Demo masking: operations sees partially masked email/phone columns."""
    columns = list(
        (
            await session.execute(
                select(ColumnCatalog)
                .join(TableCatalog, TableCatalog.id == ColumnCatalog.table_id)
                .where(
                    TableCatalog.table_name == "dim_user",
                    ColumnCatalog.column_name.in_(["email_masked", "phone_masked"]),
                )
            )
        ).scalars()
    )
    created = 0
    for column in columns:
        policy = (
            await session.execute(
                select(ColumnMaskPolicy).where(
                    ColumnMaskPolicy.role_id == role.id,
                    ColumnMaskPolicy.column_id == column.id,
                )
            )
        ).scalar_one_or_none()
        if policy is None:
            session.add(
                ColumnMaskPolicy(
                    role_id=role.id,
                    column_id=column.id,
                    mask_type="partial",
                    config={"prefix": 1, "suffix": 4},
                )
            )
            created += 1
    return created


async def _seed_operations_rls(
    session: AsyncSession,
    role: Role,
    data_source_id,
) -> int:
    """Demo RLS: operations only sees channels 1-3, including via joins/CTEs."""
    rules = {
        "fact_order": "channel_id IN (1, 2, 3)",
        "fact_order_item": (
            "order_id IN (SELECT order_id FROM fact_order WHERE channel_id IN (1, 2, 3))"
        ),
        "fact_refund": (
            "order_id IN (SELECT order_id FROM fact_order WHERE channel_id IN (1, 2, 3))"
        ),
        "dim_channel": "channel_id IN (1, 2, 3)",
        # Explicit allow rows make default-deny coverage auditable.
        "dim_date": "1=1",
        "dim_user": "1=1",
        "dim_product": "1=1",
        "fact_seckill_event": "1=1",
        "fact_inventory_snapshot": "1=1",
    }
    created = 0
    for table_name, expression in rules.items():
        policy = (
            await session.execute(
                select(RlsPolicy).where(
                    RlsPolicy.role_id == role.id,
                    RlsPolicy.data_source_id == data_source_id,
                    RlsPolicy.table_name == table_name,
                )
            )
        ).scalar_one_or_none()
        description = (
            "demo: explicit allow"
            if expression == "1=1"
            else "demo: operations restricted to channels 1-3"
        )
        if policy is None:
            session.add(
                RlsPolicy(
                    role_id=role.id,
                    data_source_id=data_source_id,
                    table_name=table_name,
                    filter_expression=expression,
                    description=description,
                    enabled=True,
                )
            )
            created += 1
        else:
            policy.filter_expression = expression
            policy.description = description
            policy.enabled = True
    return created


async def create_tables() -> None:
    """Create schema directly — development convenience only; Alembic is canonical."""
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def init(
    seed_only: bool = False,
    *,
    demo_password: str | None = None,
    include_demo_users: bool = True,
) -> SeedResult:
    """Create tables (unless seed_only) and seed built-in data."""
    if not seed_only:
        await create_tables()
    factory = get_sessionmaker()
    async with factory() as session:
        result = await seed(
            session,
            demo_password=demo_password,
            include_demo_users=include_demo_users,
        )
    logger.info("metadata initialized", extra={"extra_fields": result.counts})
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Initialize InsightFlow metadata DB")
    parser.add_argument("--seed-only", action="store_true", help="skip table creation")
    parser.add_argument(
        "--demo-password",
        default=None,
        help="password for newly seeded demo users (or set DEMO_PASSWORD)",
    )
    args = parser.parse_args()
    setup_logging()
    password = args.demo_password or get_settings().demo_password or None

    async def _run() -> SeedResult:
        try:
            return await init(seed_only=args.seed_only, demo_password=password)
        finally:
            await dispose_engine()

    result = asyncio.run(_run())
    if result.generated_credentials:
        print("Demo credentials (shown once; local development only):")
        for username, generated in result.generated_credentials:
            print(f"  {username} / {generated}")


if __name__ == "__main__":
    main()
