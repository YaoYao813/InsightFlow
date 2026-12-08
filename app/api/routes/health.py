"""Liveness and readiness endpoints (no authentication)."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request, Response
from sqlalchemy import text

from app.core.config import Settings
from app.core.schemas import BaseSchema
from app.data.olap import check_connection
from app.db.session import get_engine

router = APIRouter(tags=["health"])


class HealthResponse(BaseSchema):
    status: str
    service: str
    version: str


class ReadyChecks(BaseSchema):
    postgres: str
    olap: str
    redis: str
    vector: str
    llm: str


class ReadyResponse(BaseSchema):
    status: str
    checks: ReadyChecks


async def _check_database(settings: Settings) -> str:
    try:
        engine = get_engine(settings)
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
        return "ok"
    except Exception as exc:  # noqa: BLE001 - readiness must report
        return f"error: {exc}"[:200]


def _check_vector(settings: Settings) -> str:
    """Report the vector index state without making readiness depend on it."""
    if not settings.vector_enabled:
        return "disabled"
    try:
        from app.rag.vector_store import build_vector_store

        store = build_vector_store(settings)
        if store is None:
            return "disabled"
        count = store.count()
        return f"ok:{count}" if count > 0 else "empty"
    except Exception as exc:  # noqa: BLE001 - readiness must report
        return f"error: {exc}"[:200]


async def _check_redis(url: str) -> str:
    if not url:
        return "disabled"
    try:
        import redis.asyncio as redis

        client = redis.from_url(url, socket_connect_timeout=0.5, socket_timeout=0.5)
        try:
            await client.ping()
            return "ok"
        finally:
            await client.aclose()
    except Exception as exc:  # noqa: BLE001
        return f"error: {exc}"[:200]


@router.get("/health", response_model=HealthResponse)
async def health(request: Request) -> HealthResponse:
    """Process liveness; does not touch external dependencies."""
    settings: Settings = request.app.state.settings
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        version=settings.app_version,
    )


@router.get("/ready", response_model=ReadyResponse)
async def ready(request: Request, response: Response) -> ReadyResponse:
    """Dependency readiness. Critical: metadata DB + analytics snapshot."""
    settings: Settings = request.app.state.settings
    database, olap_result, vector = await asyncio.gather(
        _check_database(settings),
        asyncio.to_thread(check_connection, settings.duckdb_path),
        asyncio.to_thread(_check_vector, settings),
    )
    olap_ok, olap_detail = olap_result
    checks = ReadyChecks(
        postgres=database,
        olap="ok" if olap_ok else f"error: {olap_detail}"[:200],
        redis=await _check_redis(settings.redis_url),
        vector=vector,
        llm="configured" if settings.llm_api_key else "not_configured",
    )
    ready_now = database == "ok" and olap_ok
    if not ready_now:
        response.status_code = 503
    return ReadyResponse(status="ready" if ready_now else "not_ready", checks=checks)
