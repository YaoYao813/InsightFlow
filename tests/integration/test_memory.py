"""L2/L3 memory recall, approval and isolation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import PermissionDeniedError
from app.db.models import AppUser, MemoryItem
from app.memory.models import MemoryCandidateCreate
from app.memory.repository import MemoryRepository


async def _users(session: AsyncSession) -> dict[str, AppUser]:
    rows = list((await session.execute(select(AppUser))).scalars())
    return {user.username: user for user in rows}


async def test_active_memories_are_scoped(
    seeded_session: AsyncSession,
    session_factory,  # noqa: ANN001
) -> None:
    users = await _users(seeded_session)
    repository = MemoryRepository(session_factory)

    alice_memories = await repository.active_for_user(users["alice"].id)
    assert {memory.scope for memory in alice_memories} == {"user", "org"}
    assert any(memory.memory_type == "preference" for memory in alice_memories)

    admin_memories = await repository.active_for_user(users["admin"].id)
    assert {memory.scope for memory in admin_memories} == {"org"}


async def test_candidate_is_not_recalled_until_approved(
    seeded_session: AsyncSession,
    session_factory,  # noqa: ANN001
) -> None:
    users = await _users(seeded_session)
    repository = MemoryRepository(session_factory)
    candidate_id = await repository.create_candidate(
        MemoryCandidateCreate(
            scope="user",
            owner_user_id=users["alice"].id,
            memory_type="preference",
            content="用户偏好华南区域。",
        )
    )
    before = await repository.active_for_user(users["alice"].id)
    assert all("华南" not in memory.content for memory in before)

    memory_id = await repository.approve_candidate(candidate_id, users["admin"].id)
    after = await repository.active_for_user(users["alice"].id)
    assert any(memory.id == memory_id for memory in after)

    rejected_id = await repository.create_candidate(
        MemoryCandidateCreate(
            scope="user",
            owner_user_id=users["alice"].id,
            memory_type="preference",
            content="不应被召回的记忆。",
        )
    )
    await repository.reject_candidate(rejected_id, users["admin"].id)
    final = await repository.active_for_user(users["alice"].id)
    assert all("不应被召回" not in memory.content for memory in final)


async def test_expired_memories_are_not_recalled(
    seeded_session: AsyncSession,
    session_factory,  # noqa: ANN001
) -> None:
    users = await _users(seeded_session)
    seeded_session.add(
        MemoryItem(
            scope="user",
            owner_user_id=users["alice"].id,
            memory_type="preference",
            content="过期偏好。",
            status="active",
            expires_at=datetime.now(UTC) - timedelta(days=1),
        )
    )
    await seeded_session.commit()
    memories = await MemoryRepository(session_factory).active_for_user(users["alice"].id)
    assert all(memory.content != "过期偏好。" for memory in memories)


async def test_user_cannot_revoke_other_users_memory(
    seeded_session: AsyncSession,
    session_factory,  # noqa: ANN001
) -> None:
    users = await _users(seeded_session)
    repository = MemoryRepository(session_factory)
    alice_memories = await repository.active_for_user(users["alice"].id)
    target = next(memory for memory in alice_memories if memory.scope == "user")
    with pytest.raises(PermissionDeniedError):
        await repository.revoke(target.id, user_id=users["admin"].id, is_admin=False)


async def test_memory_api_permissions_and_approval(
    api_client: httpx.AsyncClient,
    seeded_session: AsyncSession,
    session_factory,  # noqa: ANN001
    auth_headers_factory,  # noqa: ANN001
) -> None:
    repository = MemoryRepository(session_factory)
    candidate_id = await repository.create_candidate(
        MemoryCandidateCreate(
            scope="org",
            memory_type="metric_rule",
            content="退款不计入 GMV。",
        )
    )

    alice = await auth_headers_factory("alice")
    listing = await api_client.get("/api/v1/memories", headers=alice)
    assert listing.status_code == 200
    assert listing.json()["data"]["total"] >= 2

    finance = await auth_headers_factory("alice")
    forbidden = await api_client.get("/api/v1/memories/candidates", headers=finance)
    assert forbidden.status_code == 403

    admin = await auth_headers_factory("admin")
    candidates = await api_client.get("/api/v1/memories/candidates", headers=admin)
    assert candidates.status_code == 200
    assert candidates.json()["data"]["total"] >= 1

    approved = await api_client.post(
        f"/api/v1/memories/candidates/{candidate_id}/approve",
        headers=admin,
    )
    assert approved.status_code == 200
    memory_id = approved.json()["data"]["memory_id"]

    alice_memories = await api_client.get("/api/v1/memories", headers=alice)
    ids = {item["id"] for item in alice_memories.json()["data"]["items"]}
    assert memory_id in ids
