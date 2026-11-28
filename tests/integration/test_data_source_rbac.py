"""Role -> data source grants are default-deny."""

from __future__ import annotations

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import DataSource


async def test_operations_cannot_query_ungranted_source(
    api_client: httpx.AsyncClient,
    seeded_session: AsyncSession,
    auth_headers_factory,  # noqa: ANN001
) -> None:
    seeded_session.add(
        DataSource(
            name="finance_ro",
            type="duckdb",
            dialect="duckdb",
            connection_secret_ref="env:FINANCE_DUCKDB_PATH",
            is_read_only=True,
            status="active",
        )
    )
    await seeded_session.commit()

    headers = await auth_headers_factory("olivia")
    response = await api_client.post(
        "/api/v1/chat",
        json={"message": "2025 年 GMV 是多少？", "data_source": "finance_ro"},
        headers=headers,
    )
    assert response.status_code == 403
    assert response.json()["code"] == 1003

    me = await api_client.get("/api/v1/auth/me", headers=headers)
    assert me.json()["data"]["data_sources"] == ["local_duckdb"]


async def test_admin_sees_all_active_sources(
    api_client: httpx.AsyncClient,
    seeded_session: AsyncSession,
    auth_headers_factory,  # noqa: ANN001
) -> None:
    seeded_session.add(
        DataSource(
            name="finance_ro",
            type="duckdb",
            dialect="duckdb",
            connection_secret_ref="env:FINANCE_DUCKDB_PATH",
            is_read_only=True,
            status="active",
        )
    )
    await seeded_session.commit()

    headers = await auth_headers_factory("admin")
    me = await api_client.get("/api/v1/auth/me", headers=headers)
    assert set(me.json()["data"]["data_sources"]) == {"local_duckdb", "finance_ro"}
