"""The static chat UI is served without authentication."""

from __future__ import annotations

import httpx


async def test_index_serves_chat_ui(api_client: httpx.AsyncClient) -> None:
    response = await api_client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "InsightFlow" in response.text
    assert "/static/app.js" in response.text
    assert "default-src 'self'" in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"


async def test_static_assets_are_served(api_client: httpx.AsyncClient) -> None:
    script = await api_client.get("/static/app.js")
    styles = await api_client.get("/static/styles.css")
    assert script.status_code == 200
    assert styles.status_code == 200
    assert "streamChat" in script.text
    assert "auth-shell" in styles.text
