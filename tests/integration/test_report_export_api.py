"""Report export API: ownership, snapshot availability, and formats."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import select

from app.db.models import AppUser
from app.db.repositories.traces import TraceRepository
from app.report.models import ReportCitation, ReportColumn, ReportSnapshot


def _snapshot() -> dict:
    return ReportSnapshot(
        question="各渠道 GMV",
        answer="抖音最高",
        sql="SELECT channel_name, SUM(pay_amount) AS gmv FROM fact_order GROUP BY 1",
        tables=["fact_order"],
        columns=[
            ReportColumn(name="channel_name", type="VARCHAR"),
            ReportColumn(name="gmv", type="DECIMAL(18,2)"),
        ],
        rows=[["抖音", "120000.50"], ["天猫", "90000.00"]],
        row_count=2,
        citations=[
            ReportCitation(title="GMV 口径", source_type="metric", snippet="GMV = 支付金额")
        ],
        created_at=datetime.now(UTC),
    ).model_dump(mode="json")


async def _create_run(session_factory, user_id, *, with_snapshot: bool = True) -> uuid.UUID:
    repository = TraceRepository(session_factory)
    run_id = await repository.create_agent_run(
        conversation_id=None,
        request_id=f"req_{uuid.uuid4().hex}",
        user_id=user_id,
        question="各渠道 GMV",
        model=None,
    )
    await repository.finish_agent_run(
        run_id,
        status="success",
        answer="抖音最高",
        result_snapshot=_snapshot() if with_snapshot else None,
    )
    return run_id


async def _alice_id(seeded_session) -> uuid.UUID:  # noqa: ANN001
    user = (
        await seeded_session.execute(select(AppUser).where(AppUser.username == "alice"))
    ).scalar_one()
    return user.id


async def test_owner_can_export_xlsx(
    api_client: httpx.AsyncClient,
    seeded_session,  # noqa: ANN001
    session_factory,  # noqa: ANN001
    auth_headers_factory,  # noqa: ANN001
) -> None:
    run_id = await _create_run(session_factory, await _alice_id(seeded_session))
    headers = await auth_headers_factory("alice")

    response = await api_client.get(f"/api/v1/runs/{run_id}/export", headers=headers)

    assert response.status_code == 200
    assert response.content[:2] == b"PK"
    assert response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert "attachment" in response.headers["content-disposition"]
    assert response.headers["cache-control"] == "no-store"


async def test_owner_can_export_pdf(
    api_client: httpx.AsyncClient,
    seeded_session,  # noqa: ANN001
    session_factory,  # noqa: ANN001
    auth_headers_factory,  # noqa: ANN001
) -> None:
    run_id = await _create_run(session_factory, await _alice_id(seeded_session))
    headers = await auth_headers_factory("alice")

    response = await api_client.get(
        f"/api/v1/runs/{run_id}/export", params={"format": "pdf"}, headers=headers
    )

    assert response.status_code == 200
    assert response.content.startswith(b"%PDF-")
    assert response.headers["content-type"] == "application/pdf"


async def test_admin_can_export_another_users_run(
    api_client: httpx.AsyncClient,
    seeded_session,  # noqa: ANN001
    session_factory,  # noqa: ANN001
    auth_headers_factory,  # noqa: ANN001
) -> None:
    run_id = await _create_run(session_factory, await _alice_id(seeded_session))
    headers = await auth_headers_factory("admin")

    response = await api_client.get(f"/api/v1/runs/{run_id}/export", headers=headers)

    assert response.status_code == 200


async def test_other_user_cannot_export(
    api_client: httpx.AsyncClient,
    seeded_session,  # noqa: ANN001
    session_factory,  # noqa: ANN001
    auth_headers_factory,  # noqa: ANN001
) -> None:
    run_id = await _create_run(session_factory, await _alice_id(seeded_session))
    headers = await auth_headers_factory("olivia")

    response = await api_client.get(f"/api/v1/runs/{run_id}/export", headers=headers)

    assert response.status_code == 403


async def test_missing_run_returns_404(
    api_client: httpx.AsyncClient,
    seeded_session,  # noqa: ANN001
    auth_headers_factory,  # noqa: ANN001
) -> None:
    headers = await auth_headers_factory("alice")

    response = await api_client.get(f"/api/v1/runs/{uuid.uuid4()}/export", headers=headers)

    assert response.status_code == 404


async def test_run_without_snapshot_returns_400(
    api_client: httpx.AsyncClient,
    seeded_session,  # noqa: ANN001
    session_factory,  # noqa: ANN001
    auth_headers_factory,  # noqa: ANN001
) -> None:
    run_id = await _create_run(
        session_factory, await _alice_id(seeded_session), with_snapshot=False
    )
    headers = await auth_headers_factory("alice")

    response = await api_client.get(f"/api/v1/runs/{run_id}/export", headers=headers)

    assert response.status_code == 400


async def test_unauthenticated_export_returns_401(
    api_client: httpx.AsyncClient,
    seeded_session,  # noqa: ANN001
    session_factory,  # noqa: ANN001
) -> None:
    run_id = await _create_run(session_factory, await _alice_id(seeded_session))

    response = await api_client.get(f"/api/v1/runs/{run_id}/export")

    assert response.status_code == 401


async def test_invalid_format_returns_400(
    api_client: httpx.AsyncClient,
    seeded_session,  # noqa: ANN001
    session_factory,  # noqa: ANN001
    auth_headers_factory,  # noqa: ANN001
) -> None:
    run_id = await _create_run(session_factory, await _alice_id(seeded_session))
    headers = await auth_headers_factory("alice")

    response = await api_client.get(
        f"/api/v1/runs/{run_id}/export", params={"format": "docx"}, headers=headers
    )

    assert response.status_code == 400


@pytest.mark.parametrize("fmt", ["xlsx", "pdf"])
async def test_export_is_repeatable(
    fmt: str,
    api_client: httpx.AsyncClient,
    seeded_session,  # noqa: ANN001
    session_factory,  # noqa: ANN001
    auth_headers_factory,  # noqa: ANN001
) -> None:
    run_id = await _create_run(session_factory, await _alice_id(seeded_session))
    headers = await auth_headers_factory("alice")

    first = await api_client.get(
        f"/api/v1/runs/{run_id}/export", params={"format": fmt}, headers=headers
    )
    second = await api_client.get(
        f"/api/v1/runs/{run_id}/export", params={"format": fmt}, headers=headers
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.content[:2] == second.content[:2]
