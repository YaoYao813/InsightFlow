"""Deterministic LLM doubles for tests and offline development."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from app.core.errors import LlmError
from app.llm.models import LlmMessage, LlmResponse, LlmUsage

Responder = Callable[[list[LlmMessage]], str | dict[str, Any]]


class FakeLlmClient:
    """Returns queued responses in order and records every prompt."""

    name = "fake"

    def __init__(
        self,
        responses: list[str | dict[str, Any]] | None = None,
        *,
        responder: Responder | None = None,
        model: str = "fake-model",
    ) -> None:
        self._responses = list(responses or [])
        self._responder = responder
        self.model = model
        self.calls: list[list[LlmMessage]] = []

    @property
    def remaining(self) -> int:
        return len(self._responses)

    async def complete(
        self,
        messages: list[LlmMessage],
        *,
        json_mode: bool = False,
        temperature: float | None = None,
        max_tokens: int | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> LlmResponse:
        self.calls.append(list(messages))
        if self._responder is not None:
            content = self._responder(messages)
        elif self._responses:
            content = self._responses.pop(0)
        else:
            raise LlmError("fake LLM has no queued response")
        if not isinstance(content, str):
            content = json.dumps(content, ensure_ascii=False)
        return LlmResponse(
            content=content,
            model=self.model,
            usage=LlmUsage(prompt_tokens=1, completion_tokens=1),
            latency_ms=0,
        )


class DisabledLlmClient:
    """Used when LLM_API_KEY is absent; fails with a readable error."""

    name = "disabled"

    async def complete(
        self,
        messages: list[LlmMessage],
        *,
        json_mode: bool = False,
        temperature: float | None = None,
        max_tokens: int | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> LlmResponse:
        raise LlmError(
            "LLM is not configured; set LLM_API_KEY in .env to enable natural-language queries"
        )
