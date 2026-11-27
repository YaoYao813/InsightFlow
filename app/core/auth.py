"""Authenticated user context and scope matching (framework-agnostic)."""

from __future__ import annotations

import uuid

from pydantic import Field

from app.core.schemas import BaseSchema


class UserContext(BaseSchema):
    """Identity attached to every request, tool call and audit row."""

    id: uuid.UUID
    username: str
    display_name: str | None = None
    roles: list[str] = Field(default_factory=list)
    scopes: list[str] = Field(default_factory=list)
    data_sources: list[str] = Field(default_factory=list)

    def has_scope(self, *required: str) -> bool:
        return has_scope(self.scopes, list(required))


def has_scope(granted: list[str], required: list[str]) -> bool:
    """Scope matching with wildcard support (`*`, `admin:*`)."""
    if not required:
        return True
    for scope in granted:
        for need in required:
            if scope in {"*", "admin:*"} or scope == need:
                return True
            if scope.endswith(":*") and need.startswith(scope[:-1]):
                return True
    return False
