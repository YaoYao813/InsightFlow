"""Health/readiness endpoints."""

from __future__ import annotations

import httpx


async def test_health(api_client: httpx.AsyncClient) -> None:
    response = await api_client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body == {"status": "ok", "service": "insightflow", "version": "0.1.0"}


async def test_ready(api_client: httpx.AsyncClient, metadata_engine) -> None:  # noqa: ANN001
    response = await api_client.get("/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["checks"]["postgres"] == "ok"
    assert body["checks"]["olap"] == "ok"
    assert body["checks"]["redis"] == "disabled"
    assert body["checks"]["vector"] == "not_configured"


async def test_request_id_roundtrip(api_client: httpx.AsyncClient) -> None:
    response = await api_client.get("/health", headers={"X-Request-ID": "req_test_123"})
    assert response.headers["X-Request-ID"] == "req_test_123"
