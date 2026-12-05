"""sql_execute tool: guard → read-only executor → audit.

Agents never touch the database directly; this tool is the only execution path.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any

from pydantic import Field

from app.core.errors import (
    AppError,
    QueryTimeoutError,
    SqlExecutionError,
    SqlGuardError,
    ToolError,
)
from app.core.schemas import BaseSchema
from app.data.audit import QueryAuditEntry, QueryAuditRepository, preview_rows
from app.sql.executor import ColumnMeta, ReadOnlyExecutor
from app.sql.policies import SecurityPolicyProvider
from app.tools.registry import ToolContext, ToolSpec


class SqlExecuteArgs(BaseSchema):
    sql: str = Field(min_length=1, max_length=20_000)
    max_rows: int | None = Field(default=None, ge=1, le=10_000)


class SqlExecuteResult(BaseSchema):
    columns: list[ColumnMeta]
    rows: list[list[Any]]
    row_count: int
    truncated: bool
    latency_ms: int
    tables: list[str]
    limit_applied: int | None = None
    rls_applied: bool = False
    masked: bool = False
    audit_id: uuid.UUID | None = None


class SqlExecuteTool:
    """Internal tool that executes governed read-only SQL and audits it."""

    # Internal agent tool. It is not exposed as an HTTP endpoint; the
    # admin-only /query/execute API remains separate and unimplemented.
    spec = ToolSpec(
        name="sql_execute",
        description="Execute a single governed read-only SQL statement and audit it",
        required_scopes=["chat:ask"],
    )

    def __init__(
        self,
        executor: ReadOnlyExecutor,
        audit_repository: QueryAuditRepository | None = None,
        policy_provider: SecurityPolicyProvider | None = None,
    ) -> None:
        self.executor = executor
        self.audit_repository = audit_repository
        self.policy_provider = policy_provider

    async def run(self, args: BaseSchema, context: ToolContext) -> SqlExecuteResult:
        if not isinstance(args, SqlExecuteArgs):
            raise TypeError("sql_execute expects SqlExecuteArgs")
        started = time.perf_counter()
        policy_set = None
        if self.policy_provider is not None:
            try:
                policy_set = await self.policy_provider.load(context.roles, context.data_source_id)
            except Exception as exc:  # noqa: BLE001 - fail closed on policy load
                await self._audit(
                    context,
                    args.sql,
                    status="error",
                    reason="security policy load failed",
                    latency_ms=_elapsed_ms(started),
                )
                raise ToolError("failed to load security policies") from exc
        try:
            result = await asyncio.to_thread(
                self.executor.execute,
                args.sql,
                rls_rules=policy_set.rls_rules if policy_set else (),
                mask_rules=policy_set.mask_rules if policy_set else (),
                require_rls_coverage=(policy_set.flags.enforce_rls if policy_set else False),
                required_pii=(
                    policy_set.pii_columns
                    if policy_set and policy_set.flags.enforce_masking
                    else frozenset()
                ),
            )
        except SqlGuardError as exc:
            await self._audit(
                context,
                args.sql,
                status="blocked",
                reason=exc.reason,
                latency_ms=_elapsed_ms(started),
            )
            raise
        except QueryTimeoutError as exc:
            await self._audit(
                context,
                args.sql,
                status="timeout",
                reason=exc.message,
                latency_ms=_elapsed_ms(started),
            )
            raise
        except SqlExecutionError as exc:
            await self._audit(
                context,
                args.sql,
                status="error",
                reason=exc.message,
                latency_ms=_elapsed_ms(started),
            )
            raise
        except AppError as exc:
            status = "blocked" if exc.code in {1003, 2001} else "error"
            await self._audit(
                context,
                args.sql,
                status=status,
                reason=exc.message,
                latency_ms=_elapsed_ms(started),
            )
            raise

        rows = result.rows
        if args.max_rows is not None:
            rows = rows[: args.max_rows]
        audit_id = await self._audit(
            context,
            result.sql,
            status="allowed",
            tables=result.tables,
            row_count=len(rows),
            latency_ms=result.latency_ms,
            result_preview=preview_rows(rows),
        )
        return SqlExecuteResult(
            columns=result.columns,
            rows=rows,
            row_count=len(rows),
            truncated=result.truncated or len(rows) < result.row_count,
            latency_ms=result.latency_ms,
            tables=result.tables,
            limit_applied=result.limit_applied,
            rls_applied=result.rls_applied,
            masked=result.masked,
            audit_id=audit_id,
        )

    async def _audit(
        self,
        context: ToolContext,
        sql_text: str,
        *,
        status: str,
        reason: str | None = None,
        tables: list[str] | None = None,
        row_count: int | None = None,
        latency_ms: int | None = None,
        result_preview: str | None = None,
    ) -> uuid.UUID | None:
        if self.audit_repository is None:
            return None
        entry = QueryAuditEntry(
            sql_text=sql_text,
            status=status,  # type: ignore[arg-type]
            user_id=context.user_id,
            data_source_id=context.data_source_id,
            agent_run_id=context.agent_run_id,
            question=context.question,
            tables=tables or [],
            row_count=row_count,
            latency_ms=latency_ms,
            block_reason=reason,
            result_preview=result_preview,
        )
        return await self.audit_repository.write(entry)


def _elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


def build_default_registry(
    executor: ReadOnlyExecutor,
    audit_repository: QueryAuditRepository | None = None,
    catalog=None,  # noqa: ANN001 - SemanticCatalog
    policy_provider: SecurityPolicyProvider | None = None,
):
    """Registry used by the agent; all DB access flows through these tools."""
    from app.semantic.catalog import get_catalog
    from app.tools.registry import ToolRegistry
    from app.tools.semantic import MetricLookupTool, SchemaLookupTool, SemanticSearchTool
    from app.tools.sql_validate import SqlValidateTool

    semantic_catalog = catalog or get_catalog()
    registry = ToolRegistry()
    registry.register(SqlExecuteTool(executor, audit_repository, policy_provider=policy_provider))
    registry.register(SqlValidateTool(executor.policy, audit_repository))
    registry.register(MetricLookupTool(semantic_catalog))
    registry.register(SchemaLookupTool(semantic_catalog))
    registry.register(SemanticSearchTool(semantic_catalog))
    return registry
