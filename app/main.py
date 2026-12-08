"""FastAPI application entrypoint."""

from __future__ import annotations

import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.agents.factory import build_agent_runner
from app.api.routes import audit, auth, chat, health, internal, memories, metrics, reports
from app.core import metrics as runtime_metrics
from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.core.logging import (
    get_logger,
    get_request_id,
    reset_request_id,
    set_request_id,
    setup_logging,
)
from app.core.rate_limit import RateLimiter, build_rate_limiter
from app.core.schemas import ApiResponse
from app.db.repositories.conversations import ConversationRepository
from app.db.repositories.traces import TraceRepository
from app.db.session import dispose_engine, get_sessionmaker
from app.llm.factory import build_llm_client
from app.llm.models import LlmClient
from app.memory.repository import MemoryRepository

logger = get_logger(__name__)
STATIC_DIR = Path(__file__).resolve().parent / "static"

_HTTP_ERROR_CODES = {
    400: 1001,
    401: 1002,
    403: 1003,
    404: 1004,
    429: 1005,
}


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None) or get_request_id()


def _envelope(
    code: int,
    message: str,
    *,
    request_id: str | None,
    data: Any = None,
) -> dict[str, Any]:
    return ApiResponse[Any](
        code=code,
        message=message,
        data=data,
        request_id=request_id,
    ).model_dump(mode="json")


def create_app(
    settings: Settings | None = None,
    *,
    llm_client: LlmClient | None = None,
    rate_limiter: RateLimiter | None = None,
) -> FastAPI:
    """Application factory (tests inject Settings and a fake LLM)."""
    cfg = settings or get_settings()
    setup_logging(cfg.log_level)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        logger.info(
            "insightflow starting",
            extra={"extra_fields": {"env": cfg.app_env, "version": cfg.app_version}},
        )
        yield
        await app.state.rate_limiter.close()
        close_llm = getattr(app.state.llm, "aclose", None)
        if close_llm is not None:
            await close_llm()
        await dispose_engine()
        logger.info("insightflow stopped")

    # Production must not expose Swagger/ReDoc; the UI and API stay available.
    docs_enabled = cfg.app_env != "production"
    app = FastAPI(
        title="InsightFlow",
        version=cfg.app_version,
        description="Read-only, auditable business analytics platform",
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
        lifespan=lifespan,
    )
    app.state.settings = cfg
    if cfg.jwt_secret == "change-me":
        logger.warning("JWT_SECRET is using the insecure default; set a long random value in .env")
    session_factory = get_sessionmaker(cfg)
    app.state.trace_repo = TraceRepository(session_factory)
    app.state.conversation_repo = ConversationRepository(session_factory)
    app.state.memory_repo = MemoryRepository(session_factory)
    app.state.llm = llm_client or build_llm_client(cfg)
    app.state.rate_limiter = rate_limiter or build_rate_limiter(cfg)
    app.state.agent_runner = build_agent_runner(
        cfg,
        llm=app.state.llm,
        trace_recorder=app.state.trace_repo,
    )

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):  # noqa: ANN001, ANN202
        incoming = request.headers.get("X-Request-ID")
        request_id = incoming[:64] if incoming else f"req_{uuid.uuid4().hex[:16]}"
        request.state.request_id = request_id
        token = set_request_id(request_id)
        try:
            response = await call_next(request)
        finally:
            reset_request_id(token)
        response.headers["X-Request-ID"] = request_id
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        if request.url.path == "/" or request.url.path.startswith("/static/"):
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; "
                "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                "connect-src 'self'; font-src 'self'; object-src 'none'; "
                "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
            )
            response.headers["X-Frame-Options"] = "DENY"
        return response

    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
        logger.warning(
            "application error",
            extra={"extra_fields": {"code": exc.code, "reason": exc.message}},
        )
        return JSONResponse(
            status_code=exc.http_status,
            content=_envelope(
                exc.code,
                exc.message,
                request_id=_request_id(request),
                data=exc.details or None,
            ),
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content=_envelope(
                1001,
                "invalid request parameters",
                request_id=_request_id(request),
                data={"errors": jsonable_encoder(exc.errors())},
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _HTTP_ERROR_CODES.get(exc.status_code, 5000)
        return JSONResponse(
            status_code=exc.status_code,
            content=_envelope(
                code,
                str(exc.detail),
                request_id=_request_id(request),
            ),
        )

    @app.middleware("http")
    async def runtime_metrics_middleware(request: Request, call_next):
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            runtime_metrics.HTTP_REQUESTS.labels(
                method=request.method, route="unmatched", status="500"
            ).inc()
            runtime_metrics.HTTP_LATENCY.labels(method=request.method, route="unmatched").observe(
                time.perf_counter() - started
            )
            raise
        route = request.scope.get("route")
        path = getattr(route, "path", None) or request.url.path
        if path != "/internal/metrics":
            runtime_metrics.HTTP_REQUESTS.labels(
                method=request.method, route=path, status=str(response.status_code)
            ).inc()
            runtime_metrics.HTTP_LATENCY.labels(method=request.method, route=path).observe(
                time.perf_counter() - started
            )
        return response

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled error", extra={"extra_fields": {"error": str(exc)}})
        return JSONResponse(
            status_code=500,
            content=_envelope(5000, "internal error", request_id=_request_id(request)),
        )

    app.include_router(health.router)
    app.include_router(internal.router)
    app.include_router(auth.router)
    app.include_router(metrics.router)
    app.include_router(audit.router)
    app.include_router(memories.router)
    app.include_router(reports.router)
    app.include_router(chat.router)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        """Serve the single-page chat UI."""
        return FileResponse(STATIC_DIR / "index.html")

    return app


app = create_app()
