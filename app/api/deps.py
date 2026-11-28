"""Shared FastAPI dependencies: DB session, authentication, scopes."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import UserContext, has_scope
from app.core.config import Settings
from app.core.errors import AuthError, PermissionDeniedError
from app.core.logging import get_request_id
from app.core.security import decode_access_token
from app.db.models import AppUser, DataSource, Role, RoleDataSource, UserRole
from app.db.session import get_sessionmaker

bearer_scheme = HTTPBearer(auto_error=False)


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Session bound to the settings attached to the running app."""
    settings: Settings = request.app.state.settings
    factory = get_sessionmaker(settings)
    async with factory() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_db_session)]


def settings_from_app(request: Request) -> Settings:
    """Return the settings bound to the running app."""
    return request.app.state.settings


def current_request_id() -> str | None:
    """Request id for envelope responses."""
    return get_request_id()


async def get_current_user(
    request: Request,
    session: SessionDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)] = None,
) -> UserContext:
    """Resolve a Bearer JWT into a database-backed UserContext."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthError("missing bearer token")
    settings: Settings = request.app.state.settings
    payload = decode_access_token(credentials.credentials, settings)
    try:
        user_id = uuid.UUID(str(payload["sub"]))
    except (ValueError, TypeError) as exc:
        raise AuthError("invalid token subject") from exc

    user = (
        await session.execute(select(AppUser).where(AppUser.id == user_id))
    ).scalar_one_or_none()
    if user is None or user.status != "active":
        raise AuthError("user not found or disabled")

    roles = list(
        (
            await session.execute(
                select(Role)
                .join(UserRole, UserRole.role_id == Role.id)
                .where(UserRole.user_id == user.id)
            )
        ).scalars()
    )
    scopes: list[str] = []
    for role in roles:
        for scope in role.scopes or []:
            if scope not in scopes:
                scopes.append(scope)
    role_names = [role.name for role in roles]
    if "admin" in role_names:
        data_sources_query = select(DataSource.name).where(DataSource.status == "active")
    else:
        data_sources_query = (
            select(DataSource.name)
            .join(RoleDataSource, RoleDataSource.data_source_id == DataSource.id)
            .where(
                RoleDataSource.role_id.in_([role.id for role in roles]),
                RoleDataSource.can_query.is_(True),
                DataSource.status == "active",
            )
            .distinct()
        )
    data_sources = list((await session.execute(data_sources_query)).scalars())
    return UserContext(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        roles=role_names,
        scopes=scopes,
        data_sources=data_sources,
    )


def require_scope(scope: str):
    """Dependency factory enforcing one scope on top of authentication."""

    async def _checker(user: Annotated[UserContext, Depends(get_current_user)]) -> UserContext:
        if not has_scope(user.scopes, [scope]):
            raise PermissionDeniedError(f"scope required: {scope}")
        return user

    return _checker


CurrentUser = Annotated[UserContext, Depends(get_current_user)]
MetricUser = Annotated[UserContext, Depends(require_scope("metric:read"))]
ChatUser = Annotated[UserContext, Depends(require_scope("chat:ask"))]
AuditUser = Annotated[UserContext, Depends(require_scope("audit:read"))]
MemoryApprover = Annotated[UserContext, Depends(require_scope("memory:approve"))]
