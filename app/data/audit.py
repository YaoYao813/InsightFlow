"""Append-only query audit persistence (query_audit table)."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Any, Literal

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.schemas import BaseSchema
from app.db.models import QueryAudit

AuditStatus = Literal["allowed", "blocked", "error", "timeout"]
SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


class QueryAuditEntry(BaseSchema):
    """One audit record. Written on success, rejection, error and timeout."""

    sql_text: str = Field(min_length=1)
    status: AuditStatus
    user_id: uuid.UUID | None = None
    data_source_id: uuid.UUID | None = None
    agent_run_id: uuid.UUID | None = None
    question: str | None = None
    tables: list[str] = Field(default_factory=list)
    row_count: int | None = None
    latency_ms: int | None = None
    block_reason: str | None = None
    result_preview: str | None = None


def sql_hash(sql_text: str) -> str:
    """Stable SHA-256 for deduplication/investigation."""
    return hashlib.sha256(sql_text.encode("utf-8")).hexdigest()


class QueryAuditRepository:
    """Write/read audit rows. There is intentionally no update or delete API."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    async def write(self, entry: QueryAuditEntry) -> uuid.UUID:
        """Persist one audit row and return its id."""
        async with self._session_factory() as session:
            row = QueryAudit(
                user_id=entry.user_id,
                data_source_id=entry.data_source_id,
                agent_run_id=entry.agent_run_id,
                question=entry.question,
                sql_text=entry.sql_text,
                sql_hash=sql_hash(entry.sql_text),
                tables=list(entry.tables),
                row_count=entry.row_count,
                latency_ms=entry.latency_ms,
                status=entry.status,
                block_reason=entry.block_reason,
                result_preview=entry.result_preview,
            )
            session.add(row)
            await session.commit()
            return row.id

    async def list_recent(self, limit: int = 20) -> list[QueryAudit]:
        """Read recent audit rows (newest first)."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(QueryAudit).order_by(QueryAudit.created_at.desc()).limit(limit)
            )
            return list(result.scalars())

    async def find_by_status(self, status: AuditStatus) -> list[QueryAudit]:
        """Read audit rows by status (used by tests/investigation)."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(QueryAudit)
                .where(QueryAudit.status == status)
                .order_by(QueryAudit.created_at.desc())
            )
            return list(result.scalars())


def preview_rows(rows: list[list[Any]], limit: int = 3, max_chars: int = 1000) -> str:
    """Serialize a small, sanitized preview for audit storage."""
    import json

    payload = rows[:limit]
    text = json.dumps(payload, ensure_ascii=False, default=str)
    return text[:max_chars]
