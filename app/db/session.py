"""Async SQLAlchemy engine/session management."""

from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from app.core.config import Settings, get_settings

_engine: AsyncEngine | None = None
_engine_url: str | None = None


def build_engine(url: str, *, echo: bool = False) -> AsyncEngine:
    """Create an async engine, with SQLite-friendly test settings."""
    kwargs: dict = {"echo": echo, "future": True}
    if url.startswith("sqlite"):
        if ":memory:" in url:
            kwargs["poolclass"] = StaticPool
            kwargs["connect_args"] = {"check_same_thread": False}
    else:
        kwargs["pool_pre_ping"] = True
    return create_async_engine(url, **kwargs)


def get_engine(settings: Settings | None = None) -> AsyncEngine:
    """Return the process-wide engine, rebuilding if the URL changes."""
    global _engine, _engine_url
    cfg = settings or get_settings()
    if _engine is None or _engine_url != cfg.database_url:
        _engine = build_engine(cfg.database_url)
        _engine_url = cfg.database_url
    return _engine


def get_sessionmaker(settings: Settings | None = None) -> async_sessionmaker[AsyncSession]:
    """Return a session factory bound to the current engine."""
    return async_sessionmaker(get_engine(settings), expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding a metadata DB session."""
    factory = get_sessionmaker()
    async with factory() as session:
        yield session


async def dispose_engine() -> None:
    """Dispose the engine (application shutdown / test teardown)."""
    global _engine, _engine_url
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _engine_url = None
