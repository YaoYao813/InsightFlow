"""Audit read API permissions and filters."""

from __future__ import annotations

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import QueryAudit


async def _seed_audit_rows(session: AsyncSession) -> None:
    session.add_all(
        [
            QueryAudit(
                sql_text="SELECT COUNT(*) FROM fact_order",
                sql_hash="a" * 64,
                status="allowed",
                row_count=1,
                latency_ms=12,
            ),
            QueryAudit(
                sql_text="DROP TABLE fact_order",
                sql_hash="b" * 64,
                status="blocked",
                block_reason="only SELECT/WITH statements are allowed",
            ),
        ]
    )
    await session.commit()


async def test_finance_can_read_audit(
    api_client: httpx.AsyncClient,
    seeded_session: AsyncSession,
    auth_headers: dict[str, str],
) -> None:
    await _seed_audit_rows(seeded_session)
    response = await api_client.get(
        "/api/v1/audit/queries", params={"size": 100}, headers=auth_headers
    )
    assert response.status_code == 200
    body = response.json()["data"]
    assert body["total"] == 2
    assert {item["status"] for item in body["items"]} == {"allowed", "blocked"}

    blocked = await api_client.get(
        "/api/v1/audit/queries", params={"status": "blocked"}, headers=auth_headers
    )
    assert blocked.json()["data"]["total"] == 1
    record = blocked.json()["data"]["items"][0]
    assert record["block_reason"]

    detail = await api_client.get(f"/api/v1/audit/queries/{record['id']}", headers=auth_headers)
    assert detail.status_code == 200
    assert detail.json()["data"]["sql_text"].startswith("DROP TABLE")


async def test_operations_cannot_read_audit(
    api_client: httpx.AsyncClient,
    seeded_session: AsyncSession,
    auth_headers_factory,  # noqa: ANN001
) -> None:
    await _seed_audit_rows(seeded_session)
    headers = await auth_headers_factory("olivia")
    response = await api_client.get("/api/v1/audit/queries", headers=headers)
    assert response.status_code == 403
    assert response.json()["code"] == 1003
