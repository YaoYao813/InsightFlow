"""LLM contracts and JSON-response parsing."""

from __future__ import annotations

import json
from typing import Any, Literal, Protocol

from pydantic import Field

from app.core.errors import LlmError
from app.core.schemas import BaseSchema

LlmRole = Literal["system", "user", "assistant"]


class LlmMessage(BaseSchema):
    role: LlmRole
    content: str


class LlmUsage(BaseSchema):
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class LlmResponse(BaseSchema):
    content: str
    model: str
    usage: LlmUsage = Field(default_factory=LlmUsage)
    latency_ms: int = 0
    # Only populated for streamed calls: time to response headers and first token.
    connect_ms: int | None = None
    ttft_ms: int | None = None


class LlmClient(Protocol):
    """Minimal async completion contract; implementations must not log prompts."""

    name: str

    async def complete(
        self,
        messages: list[LlmMessage],
        *,
        json_mode: bool = False,
        temperature: float | None = None,
        max_tokens: int | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> LlmResponse: ...


def parse_json_object(text: str) -> dict[str, Any]:
    """Parse a JSON object, tolerating markdown fences and leading prose."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = [line for line in cleaned.splitlines() if not line.strip().startswith("```")]
        cleaned = "\n".join(lines).strip()
    try:
        value = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end <= start:
            raise LlmError("LLM did not return a JSON object") from None
        try:
            value = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError as exc:
            raise LlmError(f"LLM returned invalid JSON: {exc.msg}") from exc
    if not isinstance(value, dict):
        raise LlmError("LLM JSON response must be an object")
    return value
