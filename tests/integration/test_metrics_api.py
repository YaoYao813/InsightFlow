"""Metric endpoints backed by the synced semantic layer."""

from __future__ import annotations

import httpx
from sqlalchemy.ext.asyncio import AsyncSession


async def test_list_metrics(
    api_client: httpx.AsyncClient,
    seeded_session: AsyncSession,
    auth_headers: dict[str, str],
) -> None:
    response = await api_client.get("/api/v1/metrics", params={"size": 100}, headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["code"] == 0
    assert body["data"]["total"] >= 10
    names = {item["name"] for item in body["data"]["items"]}
    assert {"gmv", "aov", "refund_rate", "repurchase_rate"} <= names


async def test_filter_metrics(
    api_client: httpx.AsyncClient,
    seeded_session: AsyncSession,
    auth_headers: dict[str, str],
) -> None:
    response = await api_client.get(
        "/api/v1/metrics", params={"q": "repurchase"}, headers=auth_headers
    )
    body = response.json()
    assert body["data"]["total"] == 1
    assert body["data"]["items"][0]["name"] == "repurchase_rate"


async def test_metric_detail(
    api_client: httpx.AsyncClient,
    seeded_session: AsyncSession,
    auth_headers: dict[str, str],
) -> None:
    response = await api_client.get("/api/v1/metrics/gmv", headers=auth_headers)
    assert response.status_code == 200
    detail = response.json()["data"]
    assert detail["name"] == "gmv"
    assert "pay_amount" in detail["sql_expression"]
    dimensions = {item["name"]: item["column_ref"] for item in detail["dimensions"]}
    assert dimensions["channel"] == "dim_channel.channel_name"
    assert "finance" in detail["access_roles"]


async def test_metric_not_found(
    api_client: httpx.AsyncClient,
    seeded_session: AsyncSession,
    auth_headers: dict[str, str],
) -> None:
    response = await api_client.get("/api/v1/metrics/does_not_exist", headers=auth_headers)
    assert response.status_code == 404
    body = response.json()
    assert body["code"] == 1004
    assert body["request_id"]


async def test_invalid_page_size(
    api_client: httpx.AsyncClient,
    seeded_session: AsyncSession,
    auth_headers: dict[str, str],
) -> None:
    response = await api_client.get("/api/v1/metrics", params={"size": 0}, headers=auth_headers)
    assert response.status_code == 400
    assert response.json()["code"] == 1001


async def test_operations_cannot_see_finance_only_metric(
    api_client: httpx.AsyncClient,
    seeded_session: AsyncSession,
    auth_headers_factory,  # noqa: ANN001
) -> None:
    headers = await auth_headers_factory("olivia")
    response = await api_client.get("/api/v1/metrics", params={"size": 100}, headers=headers)
    names = {item["name"] for item in response.json()["data"]["items"]}
    assert "refund_rate" not in names
    assert "gmv" in names

    detail = await api_client.get("/api/v1/metrics/refund_rate", headers=headers)
    assert detail.status_code == 403
    assert detail.json()["code"] == 1003


async def test_viewer_only_sees_allowed_metrics(
    api_client: httpx.AsyncClient,
    seeded_session: AsyncSession,
    auth_headers_factory,  # noqa: ANN001
) -> None:
    headers = await auth_headers_factory("vera")
    response = await api_client.get("/api/v1/metrics", params={"size": 100}, headers=headers)
    assert response.status_code == 200
    names = {item["name"] for item in response.json()["data"]["items"]}
    assert names == {"gmv", "order_count"}
