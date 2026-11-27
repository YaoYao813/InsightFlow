"""Audit read API (requires audit:read)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import Field
from sqlalchemy import func, select

from app.api.deps import AuditUser, SessionDep, current_request_id
from app.core.errors import NotFoundError
from app.core.schemas import ApiResponse, BaseSchema, PagedData, ok
from app.db.models import QueryAudit

router = APIRouter(prefix="/api/v1/audit", tags=["audit"])


class AuditItem(BaseSchema):
    id: uuid.UUID
    user_id: uuid.UUID | None = None
    question: str | None = None
    sql_text: str
    tables: list[str] = Field(default_factory=list)
    row_count: int | None = None
    latency_ms: int | None = None
    status: str
    block_reason: str | None = None
    result_preview: str | None = None
    created_at: datetime


def _to_item(row: QueryAudit) -> AuditItem:
    return AuditItem(
        id=row.id,
        user_id=row.user_id,
        question=row.question,
        sql_text=row.sql_text,
        tables=list(row.tables or []),
        row_count=row.row_count,
        latency_ms=row.latency_ms,
        status=row.status,
        block_reason=row.block_reason,
        result_preview=row.result_preview,
        created_at=row.created_at,
    )


@router.get("/queries", response_model=ApiResponse[PagedData[AuditItem]])
async def list_audit_queries(
    session: SessionDep,
    _user: AuditUser,
    user_id: Annotated[uuid.UUID | None, Query()] = None,
    status: Annotated[str | None, Query(max_length=16)] = None,
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: Annotated[datetime | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ApiResponse[PagedData[AuditItem]]:
    """Query audit history; read-only and newest first."""
    filters = []
    if user_id is not None:
        filters.append(QueryAudit.user_id == user_id)
    if status is not None:
        filters.append(QueryAudit.status == status)
    if from_ is not None:
        filters.append(QueryAudit.created_at >= from_)
    if to is not None:
        filters.append(QueryAudit.created_at <= to)
    total = (await session.execute(select(func.count(QueryAudit.id)).where(*filters))).scalar_one()
    rows = list(
        (
            await session.execute(
                select(QueryAudit)
                .where(*filters)
                .order_by(QueryAudit.created_at.desc())
                .offset((page - 1) * size)
                .limit(size)
            )
        ).scalars()
    )
    data = PagedData[AuditItem](
        items=[_to_item(row) for row in rows],
        page=page,
        size=size,
        total=total,
    )
    return ok(data, request_id=current_request_id())


@router.get("/queries/{audit_id}", response_model=ApiResponse[AuditItem])
async def get_audit_query(
    audit_id: uuid.UUID,
    session: SessionDep,
    _user: AuditUser,
) -> ApiResponse[AuditItem]:
    """Return one audit record."""
    row = await session.get(QueryAudit, audit_id)
    if row is None:
        raise NotFoundError("audit record not found")
    return ok(_to_item(row), request_id=current_request_id())
