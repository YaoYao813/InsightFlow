"""Tool contracts and scope-aware registry."""

from __future__ import annotations

import uuid
from typing import Any, Protocol

from pydantic import Field

from app.core.errors import PermissionDeniedError, ToolError
from app.core.schemas import BaseSchema


class ToolContext(BaseSchema):
    """Identity and run metadata passed to every tool call."""

    request_id: str
    user_id: uuid.UUID | None = None
    username: str | None = None
    roles: list[str] = Field(default_factory=list)
    scopes: list[str] = Field(default_factory=list)
    data_source_id: uuid.UUID | None = None
    agent_run_id: uuid.UUID | None = None
    question: str | None = None


class ToolSpec(BaseSchema):
    name: str
    description: str
    required_scopes: list[str] = Field(default_factory=list)


class Tool(Protocol):
    """Minimal tool contract; agents may only call tools through the registry."""

    spec: ToolSpec

    async def run(self, args: BaseSchema, context: ToolContext) -> Any: ...


def has_scope(granted: list[str], required: list[str]) -> bool:
    """Scope matching with wildcard support (`*`, `admin:*`)."""
    if not required:
        return True
    for scope in granted:
        for need in required:
            if scope == "*" or scope == need:
                return True
            if scope.endswith(":*") and need.startswith(scope[:-1]):
                return True
    return False


class ToolRegistry:
    """Register tools and enforce scopes before invocation."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if tool.spec.name in self._tools:
            raise ToolError(f"tool {tool.spec.name!r} is already registered")
        self._tools[tool.spec.name] = tool

    def get(self, name: str) -> Tool:
        tool = self._tools.get(name)
        if tool is None:
            raise ToolError(f"unknown tool {name!r}")
        return tool

    def list_specs(self) -> list[ToolSpec]:
        return [tool.spec for tool in self._tools.values()]

    async def invoke(
        self,
        name: str,
        args: BaseSchema,
        context: ToolContext,
    ) -> Any:
        tool = self.get(name)
        if not has_scope(context.scopes, tool.spec.required_scopes):
            raise PermissionDeniedError(
                f"scope required for tool {name}: {tool.spec.required_scopes}"
            )
        return await tool.run(args, context)
