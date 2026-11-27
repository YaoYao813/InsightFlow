"""The Phase 1 chat endpoint keeps the SSE contract but is not implemented."""

from __future__ import annotations

import httpx


async def test_chat_returns_sse_placeholder(api_client: httpx.AsyncClient) -> None:
    response = await api_client.post("/api/v1/chat", json={"message": "2025 年 GMV 是多少？"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    body = response.text
    assert "event: status" in body
    assert "event: error" in body
    assert "event: done" in body
    assert "not implemented in Phase 1" in body


async def test_chat_rejects_empty_message(api_client: httpx.AsyncClient) -> None:
    response = await api_client.post("/api/v1/chat", json={"message": ""})
    assert response.status_code == 400
    assert response.json()["code"] == 1001
