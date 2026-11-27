"""JWT login, /me and scope enforcement."""

from __future__ import annotations

import httpx
from sqlalchemy.ext.asyncio import AsyncSession


async def _login(
    client: httpx.AsyncClient,
    username: str,
    password: str,
) -> dict:
    response = await client.post(
        "/api/v1/auth/login", json={"username": username, "password": password}
    )
    return response.json()


async def test_login_and_me(
    api_client: httpx.AsyncClient,
    seeded_session: AsyncSession,
    demo_password: str,
) -> None:
    body = await _login(api_client, "alice", demo_password)
    assert body["code"] == 0
    data = body["data"]
    assert data["token_type"] == "bearer"
    assert data["expires_in"] > 0
    assert data["user"]["roles"] == ["finance"]
    assert {"chat:ask", "metric:read", "audit:read"} <= set(data["user"]["scopes"])

    me = await api_client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {data['access_token']}"},
    )
    assert me.status_code == 200
    me_data = me.json()["data"]
    assert me_data["username"] == "alice"
    assert me_data["data_sources"] == ["local_duckdb"]


async def test_login_rejects_bad_password(
    api_client: httpx.AsyncClient,
    seeded_session: AsyncSession,
) -> None:
    response = await api_client.post(
        "/api/v1/auth/login",
        json={"username": "alice", "password": "wrong-password"},
    )
    assert response.status_code == 401
    assert response.json()["code"] == 1002


async def test_metrics_requires_token(
    api_client: httpx.AsyncClient,
    seeded_session: AsyncSession,
) -> None:
    response = await api_client.get("/api/v1/metrics")
    assert response.status_code == 401
    assert response.json()["code"] == 1002


async def test_viewer_cannot_ask(
    api_client_factory,  # noqa: ANN001
    seeded_session: AsyncSession,
    demo_password: str,
) -> None:
    client = await api_client_factory()
    body = await _login(client, "vera", demo_password)
    token = body["data"]["access_token"]
    response = await client.post(
        "/api/v1/chat",
        json={"message": "2025 年 GMV 是多少？"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 403
    assert response.json()["code"] == 1003


async def test_expired_or_garbage_token_is_rejected(
    api_client: httpx.AsyncClient,
    seeded_session: AsyncSession,
) -> None:
    response = await api_client.get(
        "/api/v1/metrics", headers={"Authorization": "Bearer not-a-jwt"}
    )
    assert response.status_code == 401
