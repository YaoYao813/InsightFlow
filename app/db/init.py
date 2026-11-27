"""Initialize PostgreSQL metadata: tables (dev), built-in roles, seed users/sources.

Usage:
    python -m app.db.init                # create tables (dev) + seed
    python -m app.db.init --seed-only    # seed only; migrations own the schema
"""

from __future__ import annotations

import argparse
import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger, setup_logging
from app.db.models import AppUser, Base, DataSource, Role, UserRole
from app.db.session import dispose_engine, get_engine, get_sessionmaker

logger = get_logger(__name__)

BUILTIN_ROLES: dict[str, dict] = {
    "admin": {
        "description": "全部权限，含审计/评测/记忆审批",
        "scopes": ["admin:*"],
    },
    "finance": {
        "description": "财务指标与审计查看",
        "scopes": ["chat:ask", "metric:read", "schema:read", "audit:read"],
    },
    "operations": {
        "description": "运营指标问数",
        "scopes": ["chat:ask", "metric:read", "schema:read"],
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
]


async def seed(session: AsyncSession) -> dict[str, int]:
    """Idempotently seed roles, demo users and the local DuckDB data source."""
    created = {"roles": 0, "users": 0, "user_roles": 0, "data_sources": 0}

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
        role_by_name[name] = role

    for username, display_name, role_names in SEED_USERS:
        user = (
            await session.execute(select(AppUser).where(AppUser.username == username))
        ).scalar_one_or_none()
        if user is None:
            user = AppUser(username=username, display_name=display_name, status="active")
            session.add(user)
            await session.flush()
            created["users"] += 1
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
        session.add(
            DataSource(
                name="local_duckdb",
                type="duckdb",
                dialect="duckdb",
                connection_secret_ref="env:DUCKDB_PATH",
                is_read_only=True,
                status="active",
            )
        )
        created["data_sources"] += 1

    await session.commit()
    return created


async def create_tables() -> None:
    """Create schema directly — development convenience only; Alembic is canonical."""
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def init(seed_only: bool = False) -> dict[str, int]:
    """Create tables (unless seed_only) and seed built-in data."""
    if not seed_only:
        await create_tables()
    factory = get_sessionmaker()
    async with factory() as session:
        result = await seed(session)
    logger.info("metadata initialized", extra={"extra_fields": result})
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Initialize InsightFlow metadata DB")
    parser.add_argument("--seed-only", action="store_true", help="skip table creation")
    args = parser.parse_args()
    setup_logging()

    async def _run() -> None:
        try:
            await init(seed_only=args.seed_only)
        finally:
            await dispose_engine()

    asyncio.run(_run())


if __name__ == "__main__":
    main()
