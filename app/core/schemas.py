"""Pydantic v2 base models and the unified API response envelope."""

from __future__ import annotations

from typing import Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")


class BaseSchema(BaseModel):
    """Base model for request/response contracts."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")


class ApiResponse(BaseModel, Generic[T]):
    """Unified non-SSE response envelope (API.md §1.4)."""

    code: int = 0
    message: str = "ok"
    data: T | None = None
    request_id: str | None = None


class PageMeta(BaseSchema):
    page: int = Field(default=1, ge=1)
    size: int = Field(default=20, ge=1, le=100)
    total: int = Field(default=0, ge=0)


class PagedData(BaseSchema, Generic[T]):
    items: list[T]
    page: int = 1
    size: int = 20
    total: int = 0


def ok(data: T | None = None, *, request_id: str | None = None) -> ApiResponse[T]:
    """Build a successful envelope."""
    return ApiResponse[T](code=0, message="ok", data=data, request_id=request_id)
