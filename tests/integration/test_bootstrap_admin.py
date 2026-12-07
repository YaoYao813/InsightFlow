"""Production bootstrap creates an admin without demo users."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import verify_password
from app.db.bootstrap_admin import bootstrap_admin
from app.db.models import AppUser, Role, UserRole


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
