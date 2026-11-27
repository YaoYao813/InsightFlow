"""Structured JSON logging with request correlation id."""

from __future__ import annotations

import json
import logging
import sys
from contextvars import ContextVar, Token
from datetime import UTC, datetime
from typing import Any

_request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
_run_id_var: ContextVar[str | None] = ContextVar("run_id", default=None)


def set_request_id(request_id: str | None) -> Token[str | None]:
    """Bind a request id to the current async context."""
    return _request_id_var.set(request_id)


def reset_request_id(token: Token[str | None]) -> None:
    """Restore the previous request id."""
    _request_id_var.reset(token)


def get_request_id() -> str | None:
    """Return the current request id, if any."""
    return _request_id_var.get()


def set_run_id(run_id: str | None) -> Token[str | None]:
    """Bind an agent run id to the current async context."""
    return _run_id_var.set(run_id)


class JsonFormatter(logging.Formatter):
    """Minimal JSON formatter; never logs arguments or PII by accident."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        request_id = getattr(record, "request_id", None) or get_request_id()
        if request_id:
            payload["request_id"] = request_id
        run_id = getattr(record, "run_id", None) or _run_id_var.get()
        if run_id:
            payload["run_id"] = run_id
        extra = getattr(record, "extra_fields", None)
        if isinstance(extra, dict):
            payload.update(extra)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def setup_logging(level: str = "INFO") -> None:
    """Configure the root logger once with a JSON handler."""
    root = logging.getLogger()
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    root.setLevel(numeric_level)

    for handler in list(root.handlers):
        if getattr(handler, "_insightflow_json", False):
            root.removeHandler(handler)

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    handler._insightflow_json = True  # type: ignore[attr-defined]
    root.addHandler(handler)


def get_logger(name: str) -> logging.Logger:
    """Return a namespaced logger."""
    return logging.getLogger(name)
