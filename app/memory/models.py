"""Memory read/write contracts."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import Field

from app.core.schemas import BaseSchema

MemoryScope = Literal["user", "org", "global"]


class MemorySnippet(BaseSchema):
    """The small, prompt-safe part of a memory item."""

    id: uuid.UUID
    scope: MemoryScope
    memory_type: str
    content: str
    confidence: float = 1.0


class MemoryItemView(MemorySnippet):
    owner_user_id: uuid.UUID | None = None
    org_id: str | None = None
    source: str | None = None
    status: str
    approved_at: datetime | None = None
    expires_at: datetime | None = None
    created_at: datetime


class MemoryCandidateView(BaseSchema):
    id: uuid.UUID
    scope: MemoryScope
    owner_user_id: uuid.UUID | None = None
    memory_type: str
    content: str
    reason: str | None = None
    status: str
    source_run_id: uuid.UUID | None = None
    created_at: datetime


class MemoryApproveResult(BaseSchema):
    memory_id: uuid.UUID


class MemoryCandidateCreate(BaseSchema):
    scope: MemoryScope = "user"
    owner_user_id: uuid.UUID | None = None
    memory_type: str
    content: str = Field(min_length=1, max_length=2000)
    reason: str | None = None
    source_run_id: uuid.UUID | None = None


__all__ = ["MemoryScope", "MemorySnippet", "MemoryItemView", "MemoryCandidateView"]
