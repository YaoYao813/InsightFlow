"""LLM contracts: JSON parsing, fake client and OpenAI-compatible adapter."""

from __future__ import annotations

import json

import httpx
import pytest
from prometheus_client import REGISTRY

from app.core.errors import LlmError
from app.llm.fake import DisabledLlmClient, FakeLlmClient
from app.llm.models import LlmMessage, parse_json_object
from app.llm.openai_compatible import OpenAICompatibleClient


def test_parse_plain_json() -> None:
    assert parse_json_object('{"sql": "SELECT 1"}') == {"sql": "SELECT 1"}


def test_parse_fenced_and_prose_json() -> None:
    assert parse_json_object('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_object('结果如下：{"a": 2} 希望有帮助') == {"a": 2}


def test_parse_invalid_json_raises() -> None:
    with pytest.raises(LlmError):
        parse_json_object("not json")
    with pytest.raises(LlmError):
        parse_json_object("[1, 2]")


async def test_fake_llm_returns_queued_responses() -> None:
    fake = FakeLlmClient([{"sql": "SELECT 1"}, "plain text"])
    first = await fake.complete([LlmMessage(role="user", content="q")])
    second = await fake.complete([LlmMessage(role="user", content="q")])
    assert json.loads(first.content) == {"sql": "SELECT 1"}
    assert second.content == "plain text"
    assert len(fake.calls) == 2
    with pytest.raises(LlmError, match="no queued response"):
        await fake.complete([])


async def test_disabled_client_fails_closed() -> None:
    with pytest.raises(LlmError, match="LLM is not configured"):
        await DisabledLlmClient().complete([LlmMessage(role="user", content="q")])


async def test_openai_compatible_client_payload_and_usage() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers["Authorization"]
        captured["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "model": "deepseek-chat",
                "choices": [{"message": {"content": '{"sql":"SELECT 1"}'}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 7},
            },
        )

    client = OpenAICompatibleClient(
        api_key="secret-key",
        base_url="https://api.deepseek.com",
        model="deepseek-chat",
        transport=httpx.MockTransport(handler),
    )
    response = await client.complete([LlmMessage(role="user", content="问题")], json_mode=True)
    assert response.content == '{"sql":"SELECT 1"}'
    assert response.usage.prompt_tokens == 12
    assert response.usage.completion_tokens == 7
    assert captured["url"].endswith("/chat/completions")
    assert captured["auth"] == "Bearer secret-key"
    assert captured["payload"]["response_format"] == {"type": "json_object"}
    assert captured["payload"]["temperature"] == 0.0
    assert captured["payload"]["stream"] is False
    assert "stream_options" not in captured["payload"]


async def test_openai_compatible_client_streams_and_measures_ttft() -> None:
    captured: dict = {}
    body = (
        'data: {"model":"deepseek-chat","choices":[{"delta":{"content":"{\\"sql\\":"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"\\"SELECT 1\\"}"}}],'
        '"usage":{"prompt_tokens":10,"completion_tokens":4}}\n\n'
        "data: [DONE]\n\n"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        return httpx.Response(200, text=body)

    client = OpenAICompatibleClient(
        api_key="secret-key",
        base_url="https://api.deepseek.com",
        model="deepseek-chat",
        transport=httpx.MockTransport(handler),
    )
    response = await client.complete(
        [LlmMessage(role="user", content="问题")],
        json_mode=True,
        stream=True,
    )
    assert response.content == '{"sql":"SELECT 1"}'
    assert response.usage.prompt_tokens == 10
    assert response.usage.completion_tokens == 4
    assert response.ttft_ms is not None
    assert response.connect_ms is not None
    assert captured["payload"]["stream"] is True
    assert captured["payload"]["stream_options"] == {"include_usage": True}

    await client.aclose()
    await client.aclose()  # idempotent


async def test_openai_compatible_client_http_error_does_not_leak_body() -> None:
    before = REGISTRY.get_sample_value("insightflow_llm_errors_total", {"stage": "client"}) or 0

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="prompt fragment secret-key")

    client = OpenAICompatibleClient(
        api_key="secret-key",
        base_url="https://api.deepseek.com",
        model="deepseek-chat",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(LlmError, match="HTTP 500") as exc_info:
        await client.complete([LlmMessage(role="user", content="q")])
    assert "secret-key" not in str(exc_info.value)

    after = REGISTRY.get_sample_value("insightflow_llm_errors_total", {"stage": "client"}) or 0
    assert after == before + 1
