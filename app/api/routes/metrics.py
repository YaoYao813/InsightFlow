"""Read-only semantic metric endpoints (Phase 1)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Query
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import MetricUser, SessionDep, current_request_id
from app.core.errors import NotFoundError, PermissionDeniedError
from app.core.schemas import ApiResponse, BaseSchema, PagedData, ok
from app.db.models import MetricDefinition, MetricDimension

router = APIRouter(prefix="/api/v1", tags=["metrics"])


class MetricSummary(BaseSchema):
    name: str
    display_name: str
    description: str
    source_table: str
    owner: str | None = None
    status: str
    dimensions: list[str]


class DimensionRef(BaseSchema):
    name: str
    column_ref: str


class MetricDetail(BaseSchema):
    name: str
    display_name: str
    description: str
    sql_expression: str
    source_table: str
    default_time_column: str | None = None
    owner: str | None = None
    status: str
    version: int
    access_roles: list[str]
    dimensions: list[DimensionRef]


async def _dimensions_by_metric(
    session: AsyncSession, metric_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[MetricDimension]]:
    if not metric_ids:
        return {}
    rows = (
        await session.execute(
            select(MetricDimension)
            .where(MetricDimension.metric_id.in_(metric_ids))
            .order_by(MetricDimension.dimension_name)
        )
    ).scalars()
    grouped: dict[uuid.UUID, list[MetricDimension]] = {}
    for row in rows:
        grouped.setdefault(row.metric_id, []).append(row)
    return grouped


def _can_access(user_roles: list[str], definition: MetricDefinition) -> bool:
    if "admin" in user_roles:
        return True
    return bool(set(user_roles).intersection(definition.access_roles or []))


@router.get("/metrics", response_model=ApiResponse[PagedData[MetricSummary]])
async def list_metrics(
    session: SessionDep,
    user: MetricUser,
    q: str | None = Query(default=None, max_length=100),
    status: str | None = Query(default=None, max_length=16),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
) -> ApiResponse[PagedData[MetricSummary]]:
    """List metrics visible to the caller's roles."""
    filters = []
    if q:
        pattern = f"%{q}%"
        filters.append(
            or_(
                MetricDefinition.name.ilike(pattern),
                MetricDefinition.display_name.ilike(pattern),
                MetricDefinition.description.ilike(pattern),
            )
        )
    if status:
        filters.append(MetricDefinition.status == status)

    all_definitions = list(
        (
            await session.execute(
                select(MetricDefinition).where(*filters).order_by(MetricDefinition.name)
            )
        ).scalars()
    )
    accessible = [
        definition for definition in all_definitions if _can_access(user.roles, definition)
    ]
    total = len(accessible)
    definitions = accessible[(page - 1) * size : (page - 1) * size + size]
    dimension_map = await _dimensions_by_metric(session, [item.id for item in definitions])
    items = [
        MetricSummary(
            name=definition.name,
            display_name=definition.display_name,
            description=definition.description,
            source_table=definition.source_table,
            owner=definition.owner,
            status=definition.status,
            dimensions=[d.dimension_name for d in dimension_map.get(definition.id, [])],
        )
        for definition in definitions
    ]
    data = PagedData[MetricSummary](items=items, page=page, size=size, total=total)
    return ok(data, request_id=current_request_id())


@router.get("/metrics/{name}", response_model=ApiResponse[MetricDetail])
async def get_metric(
    name: str,
    session: SessionDep,
    user: MetricUser,
) -> ApiResponse[MetricDetail]:
    """Return one metric with SQL expression, dimensions and access roles."""
    definition = (
        await session.execute(select(MetricDefinition).where(MetricDefinition.name == name))
    ).scalar_one_or_none()
    if definition is None:
        raise NotFoundError(f"metric {name!r} not found")
    if not _can_access(user.roles, definition):
        raise PermissionDeniedError(f"role cannot access metric {name!r}")

    dimensions = list(
        (
            await session.execute(
                select(MetricDimension)
                .where(MetricDimension.metric_id == definition.id)
                .order_by(MetricDimension.dimension_name)
            )
        ).scalars()
    )
    detail = MetricDetail(
        name=definition.name,
        display_name=definition.display_name,
        description=definition.description,
        sql_expression=definition.sql_expression,
        source_table=definition.source_table,
        default_time_column=definition.default_time_column,
        owner=definition.owner,
        status=definition.status,
        version=definition.version,
        access_roles=list(definition.access_roles or []),
        dimensions=[
            DimensionRef(name=item.dimension_name, column_ref=item.column_ref)
            for item in dimensions
        ],
    )
    return ok(detail, request_id=current_request_id())
