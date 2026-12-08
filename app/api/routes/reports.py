"""Deterministic report export API (XLSX/PDF, no LLM reporter)."""

from __future__ import annotations

import asyncio
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response

from app.api.deps import ChatUser, SessionDep
from app.core.errors import AppError, AppValidationError, NotFoundError, PermissionDeniedError
from app.core.logging import get_logger
from app.db.models import AgentRun
from app.report.models import ReportSnapshot
from app.report.render_pdf import render_pdf
from app.report.render_xlsx import render_xlsx
from app.report.snapshot import snapshot_to_spec

logger = get_logger(__name__)
router = APIRouter(prefix="/api/v1", tags=["reports"])

ExportFormat = Literal["xlsx", "pdf"]
_XLSX_MEDIA = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_PDF_MEDIA = "application/pdf"


@router.get("/runs/{run_id}/export")
async def export_run(
    run_id: uuid.UUID,
    session: SessionDep,
    user: ChatUser,
    fmt: Annotated[ExportFormat, Query(alias="format")] = "xlsx",
) -> Response:
    """Export one executed run as XLSX or PDF.

    Only the run owner or an admin may export. The report is rendered from the
    bounded result snapshot stored with the run; no SQL is re-executed and no
    LLM is called.
    """
    row = await session.get(AgentRun, run_id)
    if row is None:
        raise NotFoundError("agent run not found")
    if row.user_id != user.id and "admin" not in user.roles:
        raise PermissionDeniedError("cannot export another user's run")
    if not row.result_snapshot:
        raise AppValidationError("run has no exportable result")

    try:
        snapshot = ReportSnapshot.model_validate(row.result_snapshot)
    except Exception as exc:  # noqa: BLE001 - stored data may be from an older version
        logger.exception(
            "invalid report snapshot",
            extra={"extra_fields": {"run_id": str(run_id)}},
        )
        raise AppValidationError("stored report snapshot is invalid") from exc

    try:
        spec = snapshot_to_spec(snapshot, run_id=str(run_id))
        if fmt == "xlsx":
            content = await asyncio.to_thread(render_xlsx, spec)
            media_type = _XLSX_MEDIA
        else:
            content = await asyncio.to_thread(render_pdf, spec)
            media_type = _PDF_MEDIA
    except Exception as exc:  # noqa: BLE001 - renderers are deterministic but may fail
        logger.exception(
            "report rendering failed",
            extra={"extra_fields": {"run_id": str(run_id), "format": fmt}},
        )
        raise AppError("report rendering failed") from exc

    logger.info(
        "report exported",
        extra={
            "extra_fields": {
                "run_id": str(run_id),
                "format": fmt,
                "user_id": str(user.id),
                "row_count": spec.row_count,
            }
        },
    )
    filename = f"insightflow-{run_id}.{fmt}"
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )
