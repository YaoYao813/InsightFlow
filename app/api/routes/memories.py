"""Memory read and approval endpoints."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request

from app.api.deps import CurrentUser, MemoryApprover, current_request_id
from app.core.schemas import ApiResponse, PagedData, ok
from app.memory.models import (
    MemoryApproveResult,
    MemoryCandidateView,
    MemoryItemView,
)

router = APIRouter(prefix="/api/v1/memories", tags=["memories"])


class MemoryListData(PagedData[MemoryItemView]):
    pass


class CandidateListData(PagedData[MemoryCandidateView]):
    pass


@router.get("", response_model=ApiResponse[MemoryListData])
async def list_memories(
    request: Request,
    user: CurrentUser,
    scope: Annotated[str | None, Query(max_length=16)] = None,
    memory_type: Annotated[str | None, Query(alias="type", max_length=32)] = None,
    status: Annotated[str | None, Query(max_length=16)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ApiResponse[MemoryListData]:
    repository = request.app.state.memory_repo
    items = await repository.list_items(
        user.id,
        is_admin="admin" in user.roles,
        scope=scope,
        memory_type=memory_type,
        status=status,
        limit=1000,
    )
    total = len(items)
    paged = items[(page - 1) * size : (page - 1) * size + size]
    return ok(
        MemoryListData(items=paged, page=page, size=size, total=total),
        request_id=current_request_id(),
    )


@router.get("/candidates", response_model=ApiResponse[CandidateListData])
async def list_candidates(
    request: Request,
    _user: MemoryApprover,
    status: Annotated[str, Query(max_length=16)] = "pending",
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ApiResponse[CandidateListData]:
    repository = request.app.state.memory_repo
    items = await repository.list_candidates(status=status, limit=1000)
    total = len(items)
    paged = items[(page - 1) * size : (page - 1) * size + size]
    return ok(
        CandidateListData(items=paged, page=page, size=size, total=total),
        request_id=current_request_id(),
    )


@router.post(
    "/candidates/{candidate_id}/approve",
    response_model=ApiResponse[MemoryApproveResult],
)
async def approve_candidate(
    candidate_id: uuid.UUID,
    request: Request,
    user: MemoryApprover,
) -> ApiResponse[MemoryApproveResult]:
    memory_id = await request.app.state.memory_repo.approve_candidate(candidate_id, user.id)
    return ok(
        MemoryApproveResult(memory_id=memory_id),
        request_id=current_request_id(),
    )


@router.post("/candidates/{candidate_id}/reject", response_model=ApiResponse[None])
async def reject_candidate(
    candidate_id: uuid.UUID,
    request: Request,
    user: MemoryApprover,
) -> ApiResponse[None]:
    await request.app.state.memory_repo.reject_candidate(candidate_id, user.id)
    return ok(None, request_id=current_request_id())


@router.delete("/{memory_id}", response_model=ApiResponse[None])
async def revoke_memory(
    memory_id: uuid.UUID,
    request: Request,
    user: CurrentUser,
) -> ApiResponse[None]:
    await request.app.state.memory_repo.revoke(
        memory_id,
        user_id=user.id,
        is_admin="admin" in user.roles,
    )
    return ok(None, request_id=current_request_id())
