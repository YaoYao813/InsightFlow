"""Create or rotate the production admin without seeding demo users.

Usage:
    ADMIN_PASSWORD='...' python -m app.db.bootstrap_admin
    ADMIN_USERNAME=ops ADMIN_PASSWORD='...' python -m app.db.bootstrap_admin
"""

from __future__ import annotations

import argparse
import asyncio
import os

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import setup_logging
from app.core.security import hash_password
from app.db.init import seed
from app.db.models import AppUser, Role, UserRole
from app.db.session import dispose_engine, get_sessionmaker


async def bootstrap_admin(
    session: AsyncSession,
    *,
    username: str = "admin",
    password: str,
) -> None:
    """Ensure built-in roles/data source exist, then set the admin credential."""
    await seed(session, include_demo_users=False)
    admin_role = (await session.execute(select(Role).where(Role.name == "admin"))).scalar_one()
    user = (
        await session.execute(select(AppUser).where(AppUser.username == username))
    ).scalar_one_or_none()
    if user is None:
        user = AppUser(username=username, display_name="Administrator", status="active")
        session.add(user)
        await session.flush()
    user.password_hash = hash_password(password)
    user.status = "active"
    link = (
        await session.execute(
            select(UserRole).where(
                UserRole.user_id == user.id,
                UserRole.role_id == admin_role.id,
            )
        )
    ).scalar_one_or_none()
    if link is None:
        session.add(UserRole(user_id=user.id, role_id=admin_role.id))
    await session.commit()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bootstrap a production admin user")
    parser.add_argument("--username", default=os.environ.get("ADMIN_USERNAME", "admin"))
    args = parser.parse_args(argv)
    password = os.environ.get("ADMIN_PASSWORD", "")
    if len(password) < 12:
        print("ADMIN_PASSWORD must be set and at least 12 characters")
        return 2
    setup_logging()

    async def run() -> None:
        factory = get_sessionmaker()
        try:
            async with factory() as session:
                await bootstrap_admin(session, username=args.username, password=password)
        finally:
            await dispose_engine()

    asyncio.run(run())
    print(f"admin user ready: {args.username}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
