"""OpenAI-compatible chat completions client (DeepSeek default)."""

from __future__ import annotations

import time
from typing import Any

import httpx

from app.core.errors import LlmError
from app.llm.models import LlmMessage, LlmResponse, LlmUsage


class OpenAICompatibleClient:
    """Calls `POST {base_url}/chat/completions` with a bearer token."""

    name = "openai_compatible"

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        temperature: float = 0.0,
        timeout_seconds: float = 60.0,
        max_tokens: int = 2000,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.temperature = temperature
        self.timeout_seconds = timeout_seconds
        self.max_tokens = max_tokens
        self.transport = transport

    async def complete(
        self,
        messages: list[LlmMessage],
        *,
        json_mode: bool = False,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LlmResponse:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [message.model_dump() for message in messages],
            "temperature": self.temperature if temperature is None else temperature,
            "max_tokens": self.max_tokens if max_tokens is None else max_tokens,
            "stream": False,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds, transport=self.transport
            ) as client:
                response = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
        except httpx.TimeoutException as exc:
            raise LlmError("LLM request timed out") from exc
        except httpx.HTTPError as exc:
            raise LlmError("LLM request failed") from exc

        if response.status_code >= 400:
            # Never echo the response body: it can contain prompt fragments.
            raise LlmError(f"LLM returned HTTP {response.status_code}")
        try:
            body = response.json()
            choice = body["choices"][0]
            content = choice["message"]["content"]
            usage = body.get("usage") or {}
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LlmError("LLM returned an unexpected response shape") from exc
        if not isinstance(content, str):
            raise LlmError("LLM returned empty content")

        return LlmResponse(
            content=content,
            model=str(body.get("model") or self.model),
            usage=LlmUsage(
                prompt_tokens=int(usage.get("prompt_tokens") or 0),
                completion_tokens=int(usage.get("completion_tokens") or 0),
            ),
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
