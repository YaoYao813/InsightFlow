"""Shared FastAPI dependencies."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.logging import get_request_id
from app.db.session import get_sessionmaker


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
