"""OpenAI-compatible chat completions client (DeepSeek default)."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any, NoReturn

import httpx

from app.core.errors import LlmError
from app.core.logging import get_logger
from app.core.metrics import LLM_ERRORS
from app.llm.models import LlmMessage, LlmResponse, LlmUsage

logger = get_logger(__name__)


def _llm_error(message: str, *, cause: Exception | None = None) -> NoReturn:
    """Count one client-side LLM failure, then raise a safe error."""
    LLM_ERRORS.labels(stage="client").inc()
    error = LlmError(message)
    if cause is not None:
        raise error from cause
    raise error


class OpenAICompatibleClient:
    """Calls `POST {base_url}/chat/completions` with a bearer token.

    One ``httpx.AsyncClient`` is reused so consecutive LLM calls share the
    TCP/TLS connection instead of paying a handshake per request.
    """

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
        thinking: bool | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.temperature = temperature
        self.timeout_seconds = timeout_seconds
        self.max_tokens = max_tokens
        self.thinking = thinking
        self.transport = transport
        self._client: httpx.AsyncClient | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def _http_client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        if self._client is None or self._loop is not loop:
            # A client is bound to one event loop; tests may create fresh loops.
            self._client = httpx.AsyncClient(
                timeout=self.timeout_seconds,
                transport=self.transport,
                limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
            )
            self._loop = loop
        return self._client

    async def aclose(self) -> None:
        """Release pooled connections; safe to call more than once."""
        client, self._client = self._client, None
        self._loop = None
        if client is not None:
            await client.aclose()

    async def complete(
        self,
        messages: list[LlmMessage],
        *,
        json_mode: bool = False,
        temperature: float | None = None,
        max_tokens: int | None = None,
        stream: bool = False,
        extra_body: dict[str, Any] | None = None,
    ) -> LlmResponse:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [message.model_dump() for message in messages],
            "temperature": self.temperature if temperature is None else temperature,
            "max_tokens": self.max_tokens if max_tokens is None else max_tokens,
            "stream": stream,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        if stream:
            payload["stream_options"] = {"include_usage": True}
        if self.thinking is False:
            payload["thinking"] = {"type": "disabled"}
        if extra_body:
            payload.update(extra_body)

        started = time.perf_counter()
        connect_ms: int | None = None
        ttft_ms: int | None = None
        usage: dict[str, Any] = {}
        model_name = self.model
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        client = self._http_client()
        try:
            if stream:
                async with client.stream("POST", url, headers=headers, json=payload) as response:
                    connect_ms = int((time.perf_counter() - started) * 1000)
                    if response.status_code >= 400:
                        _llm_error(f"LLM returned HTTP {response.status_code}")
                    content, usage, model_name, ttft_ms = await self._read_stream(response, started)
            else:
                response = await client.post(url, headers=headers, json=payload)
                if response.status_code >= 400:
                    # Never echo the response body: it can contain prompt fragments.
                    _llm_error(f"LLM returned HTTP {response.status_code}")
                try:
                    body = response.json()
                    choice = body["choices"][0]
                    content = choice["message"]["content"]
                    usage = body.get("usage") or {}
                    model_name = str(body.get("model") or self.model)
                except (ValueError, KeyError, IndexError, TypeError) as exc:
                    _llm_error("LLM returned an unexpected response shape", cause=exc)
        except httpx.TimeoutException as exc:
            _llm_error("LLM request timed out", cause=exc)
        except httpx.HTTPError as exc:
            _llm_error("LLM request failed", cause=exc)

        if not isinstance(content, str) or not content:
            _llm_error("LLM returned empty content")

        latency_ms = int((time.perf_counter() - started) * 1000)
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        logger.info(
            "llm call",
            extra={
                "extra_fields": {
                    "model": model_name,
                    "stream": stream,
                    "latency_ms": latency_ms,
                    "connect_ms": connect_ms,
                    "ttft_ms": ttft_ms,
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                }
            },
        )
        return LlmResponse(
            content=content,
            model=model_name,
            usage=LlmUsage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
            ),
            latency_ms=latency_ms,
            connect_ms=connect_ms,
            ttft_ms=ttft_ms,
        )

    async def _read_stream(
        self,
        response: httpx.Response,
        started: float,
    ) -> tuple[str, dict[str, Any], str, int | None]:
        parts: list[str] = []
        usage: dict[str, Any] = {}
        model_name = self.model
        first_token_at: float | None = None
        async for line in response.aiter_lines():
            if not line or line.startswith(":"):
                continue
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                # Drain the iterator so httpx can close the response cleanly.
                continue
            try:
                chunk = json.loads(data)
            except json.JSONDecodeError:
                continue
            if not isinstance(chunk, dict):
                continue
            if chunk.get("error"):
                _llm_error("LLM stream returned an error")
            if chunk.get("model"):
                model_name = str(chunk["model"])
            if chunk.get("usage"):
                usage = chunk["usage"]
            choices = chunk.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta") or choices[0].get("message") or {}
            piece = delta.get("content")
            if isinstance(piece, str) and piece:
                if first_token_at is None:
                    first_token_at = time.perf_counter()
                parts.append(piece)
        ttft_ms = int((first_token_at - started) * 1000) if first_token_at is not None else None
        return "".join(parts), usage, model_name, ttft_ms
