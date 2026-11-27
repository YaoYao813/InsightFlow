"""Local username/password login and current-user endpoint."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, SessionDep, current_request_id
from app.core.config import Settings
from app.core.errors import AuthError
from app.core.schemas import ApiResponse, BaseSchema, ok
from app.core.security import create_access_token, verify_password
from app.db.models import AppUser, Role, UserRole

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class LoginRequest(BaseSchema):
    username: str
    password: str


class AuthUser(BaseSchema):
    id: uuid.UUID
    username: str
    display_name: str | None = None
    roles: list[str]
    scopes: list[str]


class LoginData(BaseSchema):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: AuthUser


class MeData(AuthUser):
    data_sources: list[str]


async def _load_auth_user(session: AsyncSession, user: AppUser) -> AuthUser:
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
    return AuthUser(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        roles=[role.name for role in roles],
        scopes=scopes,
    )


@router.post("/login", response_model=ApiResponse[LoginData])
async def login(
    payload: LoginRequest,
    request: Request,
    session: SessionDep,
) -> ApiResponse[LoginData]:
    """Authenticate a local user and issue a JWT."""
    user = (
        await session.execute(select(AppUser).where(AppUser.username == payload.username))
    ).scalar_one_or_none()
    if (
        user is None
        or user.status != "active"
        or not verify_password(payload.password, user.password_hash)
    ):
        raise AuthError("invalid username or password")

    auth_user = await _load_auth_user(session, user)
    settings: Settings = request.app.state.settings
    token, expires_in = create_access_token(
        user_id=user.id,
        username=user.username,
        roles=auth_user.roles,
        scopes=auth_user.scopes,
        settings=settings,
    )
    return ok(
        LoginData(
            access_token=token,
            expires_in=expires_in,
            user=auth_user,
        ),
        request_id=current_request_id(),
    )


@router.get("/me", response_model=ApiResponse[MeData])
async def me(user: CurrentUser) -> ApiResponse[MeData]:
    """Return the authenticated user's roles, scopes and data sources."""
    data = MeData(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        roles=user.roles,
        scopes=user.scopes,
        data_sources=user.data_sources,
    )
    return ok(data, request_id=current_request_id())
