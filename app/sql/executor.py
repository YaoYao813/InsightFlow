"""Read-only SQL executor. Guard runs first, always."""

from __future__ import annotations

import threading
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import duckdb
import sqlglot
from pydantic import BaseModel, Field

from app.core.errors import PermissionDeniedError, QueryTimeoutError, SqlExecutionError
from app.data.olap import connect_read_only
from app.sql.guard import GuardPolicy, validate_sql
from app.sql.masking import MaskRule, apply_masking
from app.sql.rls import RlsRule, apply_rls


class ColumnMeta(BaseModel):
    name: str
    type: str = "UNKNOWN"


class QueryResult(BaseModel):
    columns: list[ColumnMeta] = Field(default_factory=list)
    rows: list[list[Any]] = Field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    latency_ms: int = 0
    sql: str = ""
    tables: list[str] = Field(default_factory=list)
    limit_applied: int | None = None
    rls_applied: bool = False
    masked: bool = False


class ReadOnlyExecutor:
    """Execute governance-approved SQL against a read-only DuckDB snapshot."""

    def __init__(
        self,
        db_path: Path | str,
        policy: GuardPolicy,
        *,
        max_rows: int | None = None,
        timeout_ms: int = 30_000,
    ) -> None:
        self.db_path = Path(db_path)
        self.policy = policy
        self.max_rows = max_rows or policy.max_rows
        self.timeout_ms = timeout_ms

    def execute(
        self,
        sql: str,
        *,
        rls_rules: Sequence[RlsRule] = (),
        mask_rules: Sequence[MaskRule] = (),
        require_rls_coverage: bool = False,
        required_pii: frozenset[tuple[str, str]] = frozenset(),
    ) -> QueryResult:
        """Validate, enforce policy coverage, apply RLS/masking, then execute."""
        guarded = validate_sql(sql, self.policy)
        if require_rls_coverage:
            covered = {rule.table_name.lower() for rule in rls_rules}
            missing = [table for table in guarded.tables if table not in covered]
            if missing:
                raise PermissionDeniedError(
                    "RLS policy coverage missing for tables: " + ", ".join(missing)
                )
        expression = sqlglot.parse_one(guarded.sql, read=self.policy.dialect)
        if mask_rules or required_pii:
            expression = apply_masking(
                expression,
                mask_rules,
                required_pii=required_pii,
                dialect=self.policy.dialect,
            )
        if rls_rules:
            expression = apply_rls(expression, rls_rules, dialect=self.policy.dialect)
        effective_sql = expression.sql(dialect=self.policy.dialect)

        start = time.perf_counter()
        connection = connect_read_only(self.db_path)
        timer = threading.Timer(self.timeout_ms / 1000, connection.interrupt)
        timer.daemon = True
        timer.start()
        try:
            cursor = connection.execute(effective_sql)
            description = cursor.description or []
            columns = [
                ColumnMeta(name=str(item[0]), type=str(item[1]) if len(item) > 1 else "UNKNOWN")
                for item in description
            ]
            rows = [list(row) for row in cursor.fetchmany(self.max_rows + 1)]
            truncated = len(rows) > self.max_rows or (
                len(rows) == self.max_rows and guarded.limit_applied >= self.max_rows
            )
            rows = rows[: self.max_rows]
            latency_ms = int((time.perf_counter() - start) * 1000)
            return QueryResult(
                columns=columns,
                rows=rows,
                row_count=len(rows),
                truncated=truncated,
                latency_ms=latency_ms,
                sql=effective_sql,
                tables=list(guarded.tables),
                limit_applied=guarded.limit_applied,
                rls_applied=bool(rls_rules),
                masked=bool(mask_rules),
            )
        except duckdb.InterruptException as exc:
            raise QueryTimeoutError(f"query exceeded timeout of {self.timeout_ms} ms") from exc
        except duckdb.Error as exc:
            raise SqlExecutionError(_readable_duckdb_error(exc)) from exc
        finally:
            timer.cancel()
            connection.close()


def _readable_duckdb_error(exc: Exception) -> str:
    message = str(exc).strip().replace("\n", " ")
    return message[:500] or exc.__class__.__name__
