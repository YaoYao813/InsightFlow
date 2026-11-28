"""Layered application errors mapped to API envelope codes (see API.md §1.5)."""

from __future__ import annotations

from typing import Any


class AppError(Exception):
    """Base class for errors that are safe to expose to API clients."""

    code: int = 5000
    http_status: int = 500
    default_message: str = "internal error"

    def __init__(
        self,
        message: str | None = None,
        *,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.message = message or self.default_message
        self.details = details or {}
        self.headers = headers or {}
        super().__init__(self.message)


class AppValidationError(AppError):
    code = 1001
    http_status = 400
    default_message = "invalid request parameters"


class AuthError(AppError):
    code = 1002
    http_status = 401
    default_message = "authentication required"


class PermissionDeniedError(AppError):
    code = 1003
    http_status = 403
    default_message = "permission denied"


class NotFoundError(AppError):
    code = 1004
    http_status = 404
    default_message = "resource not found"


class RateLimitError(AppError):
    code = 1005
    http_status = 429
    default_message = "rate limit exceeded"

    def __init__(
        self,
        message: str | None = None,
        *,
        retry_after: int = 60,
    ) -> None:
        super().__init__(
            message,
            details={"retry_after": retry_after},
            headers={"Retry-After": str(retry_after)},
        )


class SqlGuardError(AppError):
    """SQL failed deterministic governance checks."""

    code = 2001
    http_status = 400
    default_message = "SQL validation failed"

    def __init__(
        self,
        reason: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.reason = reason
        payload = {"reason": reason}
        if details:
            payload.update(details)
        super().__init__(f"SQL validation failed: {reason}", details=payload)


class SqlExecutionError(AppError):
    code = 2002
    http_status = 400
    default_message = "SQL execution failed"


class QueryTimeoutError(AppError):
    code = 2003
    http_status = 504
    default_message = "query timed out"


class RowLimitExceededError(AppError):
    code = 2004
    http_status = 400
    default_message = "row limit exceeded"


class LlmError(AppError):
    code = 3001
    http_status = 502
    default_message = "LLM call failed"


class ToolError(AppError):
    code = 3002
    http_status = 502
    default_message = "tool call failed"


class EvalError(AppError):
    code = 4001
    http_status = 400
    default_message = "evaluation error"


class SemanticValidationError(AppError):
    """Semantic YAML is invalid; surfaced to CLI with all failures."""

    code = 1001
    http_status = 400
    default_message = "semantic definition is invalid"

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__(
            "semantic definition is invalid: " + "; ".join(errors),
            details={"errors": errors},
        )
