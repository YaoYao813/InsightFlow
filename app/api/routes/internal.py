"""Internal operational endpoints; restrict at the reverse proxy."""

from __future__ import annotations

from fastapi import APIRouter, Response
from prometheus_client import CONTENT_TYPE_LATEST

from app.core.metrics import metrics_payload

router = APIRouter(tags=["internal"], include_in_schema=False)


@router.get("/internal/metrics")
async def prometheus_metrics() -> Response:
    """Prometheus scrape endpoint."""
    return Response(content=metrics_payload(), media_type=CONTENT_TYPE_LATEST)
