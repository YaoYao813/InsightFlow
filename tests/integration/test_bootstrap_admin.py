"""Production bootstrap creates an admin without demo users."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import verify_password
from app.db.bootstrap_admin import bootstrap_admin
from app.db.models import AppUser, Role, UserRole
from app.db.security_check import collect_security_issues
from app.semantic.loader import sync_bundle
from app.semantic.models import SemanticBundle


async def test_bootstrap_admin_without_demo_users(session: AsyncSession) -> None:
    await bootstrap_admin(
        session,
        username="prodadmin",
        password="strong-production-password",
    )

    user = (
        await session.execute(select(AppUser).where(AppUser.username == "prodadmin"))
    ).scalar_one()
    assert verify_password("strong-production-password", user.password_hash)

    admin_role = (await session.execute(select(Role).where(Role.name == "admin"))).scalar_one()
    link = (
        await session.execute(
            select(UserRole).where(
                UserRole.user_id == user.id,
                UserRole.role_id == admin_role.id,
            )
        )
    ).scalar_one()
    assert link

    demo = (
        await session.execute(select(AppUser).where(AppUser.username == "alice"))
    ).scalar_one_or_none()
    assert demo is None


async def test_sync_then_bootstrap_installs_mask_policies(
    session: AsyncSession,
    semantic_bundle: SemanticBundle,
) -> None:
    """Production order: semantic sync first, then bootstrap_admin.

    The catalogue must exist before bootstrap_admin runs so the operations
    column-mask policies are installed; otherwise security_check fails closed.
    """
    await sync_bundle(session, semantic_bundle)
    await session.commit()
    await bootstrap_admin(
        session,
        username="prodadmin",
        password="strong-production-password",
    )

    allowed_tables = {
        name.lower() for name, table in semantic_bundle.warehouse.tables.items() if table.allowed
    }
    assert await collect_security_issues(session, allowed_tables) == []
