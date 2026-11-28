"""PostgreSQL-backed memory repository with approval workflow."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime

from sqlalchemy import and_, or_, select

from app.core.errors import NotFoundError, PermissionDeniedError
from app.db.models import MemoryCandidate, MemoryItem
from app.memory.models import (
    MemoryCandidateCreate,
    MemoryCandidateView,
    MemoryItemView,
    MemorySnippet,
)

SessionFactory = Callable[[], AbstractAsyncContextManager]


class MemoryRepository:
    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    async def active_for_user(
        self,
        user_id: uuid.UUID,
        *,
        org_id: str = "default",
        limit: int = 6,
    ) -> list[MemorySnippet]:
        """Only active, unexpired user/org/global memories are recallable."""
        now = datetime.now(UTC)
        async with self._session_factory() as session:
            rows = (
                await session.execute(
                    select(MemoryItem)
                    .where(
                        MemoryItem.status == "active",
                        or_(MemoryItem.expires_at.is_(None), MemoryItem.expires_at > now),
                        or_(
                            and_(
                                MemoryItem.scope == "user",
                                MemoryItem.owner_user_id == user_id,
                            ),
                            and_(
                                MemoryItem.scope.in_(["org", "global"]),
                                or_(
                                    MemoryItem.org_id.is_(None),
                                    MemoryItem.org_id == org_id,
                                ),
                            ),
                        ),
                    )
                    .order_by(MemoryItem.confidence.desc(), MemoryItem.created_at.desc())
                    .limit(limit)
                )
            ).scalars()
            return [
                MemorySnippet(
                    id=row.id,
                    scope=row.scope,  # type: ignore[arg-type]
                    memory_type=row.memory_type,
                    content=row.content,
                    confidence=float(row.confidence or 1),
                )
                for row in rows
            ]

    async def list_items(
        self,
        user_id: uuid.UUID,
        *,
        is_admin: bool,
        scope: str | None = None,
        memory_type: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[MemoryItemView]:
        filters = []
        if not is_admin:
            filters.append(
                or_(
                    MemoryItem.owner_user_id == user_id,
                    MemoryItem.scope.in_(["org", "global"]),
                )
            )
        if scope:
            filters.append(MemoryItem.scope == scope)
        if memory_type:
            filters.append(MemoryItem.memory_type == memory_type)
        if status:
            filters.append(MemoryItem.status == status)
        async with self._session_factory() as session:
            rows = (
                await session.execute(
                    select(MemoryItem)
                    .where(*filters)
                    .order_by(MemoryItem.created_at.desc())
                    .limit(limit)
                )
            ).scalars()
            return [_item_view(row) for row in rows]

    async def list_candidates(
        self, *, status: str = "pending", limit: int = 100
    ) -> list[MemoryCandidateView]:
        async with self._session_factory() as session:
            rows = (
                await session.execute(
                    select(MemoryCandidate)
                    .where(MemoryCandidate.status == status)
                    .order_by(MemoryCandidate.created_at.desc())
                    .limit(limit)
                )
            ).scalars()
            return [
                MemoryCandidateView(
                    id=row.id,
                    scope=row.scope,  # type: ignore[arg-type]
                    owner_user_id=row.owner_user_id,
                    memory_type=row.memory_type,
                    content=row.content,
                    reason=row.reason,
                    status=row.status,
                    source_run_id=row.source_run_id,
                    created_at=row.created_at,
                )
                for row in rows
            ]

    async def create_candidate(
        self,
        payload: MemoryCandidateCreate,
    ) -> uuid.UUID:
        async with self._session_factory() as session:
            row = MemoryCandidate(
                scope=payload.scope,
                owner_user_id=payload.owner_user_id,
                memory_type=payload.memory_type,
                content=payload.content,
                reason=payload.reason,
                source_run_id=payload.source_run_id,
                status="pending",
            )
            session.add(row)
            await session.commit()
            return row.id

    async def approve_candidate(
        self,
        candidate_id: uuid.UUID,
        reviewer_id: uuid.UUID,
    ) -> uuid.UUID:
        async with self._session_factory() as session:
            candidate = await session.get(MemoryCandidate, candidate_id)
            if candidate is None:
                raise NotFoundError("memory candidate not found")
            if candidate.status != "pending":
                raise PermissionDeniedError("memory candidate is not pending")
            now = datetime.now(UTC)
            memory = MemoryItem(
                scope=candidate.scope,
                owner_user_id=candidate.owner_user_id,
                org_id="default" if candidate.scope == "org" else None,
                memory_type=candidate.memory_type,
                content=candidate.content,
                source=f"candidate:{candidate.id}",
                confidence=1,
                status="active",
                approved_by=reviewer_id,
                approved_at=now,
            )
            session.add(memory)
            candidate.status = "approved"
            candidate.reviewed_by = reviewer_id
            candidate.reviewed_at = now
            await session.commit()
            return memory.id

    async def reject_candidate(
        self,
        candidate_id: uuid.UUID,
        reviewer_id: uuid.UUID,
    ) -> None:
        async with self._session_factory() as session:
            candidate = await session.get(MemoryCandidate, candidate_id)
            if candidate is None:
                raise NotFoundError("memory candidate not found")
            candidate.status = "rejected"
            candidate.reviewed_by = reviewer_id
            candidate.reviewed_at = datetime.now(UTC)
            await session.commit()

    async def revoke(
        self,
        memory_id: uuid.UUID,
        *,
        user_id: uuid.UUID,
        is_admin: bool,
    ) -> None:
        async with self._session_factory() as session:
            memory = await session.get(MemoryItem, memory_id)
            if memory is None:
                raise NotFoundError("memory not found")
            if not is_admin and not (memory.scope == "user" and memory.owner_user_id == user_id):
                raise PermissionDeniedError("cannot revoke this memory")
            memory.status = "revoked"
            await session.commit()


def _item_view(row: MemoryItem) -> MemoryItemView:
    return MemoryItemView(
        id=row.id,
        scope=row.scope,  # type: ignore[arg-type]
        memory_type=row.memory_type,
        content=row.content,
        confidence=float(row.confidence or 1),
        owner_user_id=row.owner_user_id,
        org_id=row.org_id,
        source=row.source,
        status=row.status,
        approved_at=row.approved_at,
        expires_at=row.expires_at,
        created_at=row.created_at,
    )
