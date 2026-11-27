"""Read-only executor: guard integration, limits, errors and timeout."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.errors import QueryTimeoutError, SqlExecutionError, SqlGuardError
from app.sql.executor import ReadOnlyExecutor
from app.sql.guard import GuardPolicy


def test_execute_returns_columns_and_rows(executor: ReadOnlyExecutor) -> None:
    result = executor.execute("SELECT COUNT(*) AS n FROM fact_order")
    assert result.row_count == 1
    assert result.columns[0].name == "n"
    assert result.row_count <= 1000
    assert result.tables == ["fact_order"]


def test_auto_limit_truncates_result(guard_policy: GuardPolicy, warehouse_path: Path) -> None:
    policy = GuardPolicy(
        allowed_tables=guard_policy.allowed_tables,
        allowed_columns=guard_policy.allowed_columns,
        max_rows=10,
    )
    executor = ReadOnlyExecutor(warehouse_path, policy, max_rows=10)
    result = executor.execute("SELECT order_id FROM fact_order")
    assert result.row_count == 10
    assert result.limit_applied == 10
    assert result.truncated is True


def test_dml_is_blocked_even_at_executor(executor: ReadOnlyExecutor) -> None:
    with pytest.raises(SqlGuardError):
        executor.execute("DELETE FROM fact_order")


def test_missing_warehouse_is_readable_error(tmp_path: Path, guard_policy: GuardPolicy) -> None:
    executor = ReadOnlyExecutor(tmp_path / "missing.duckdb", guard_policy)
    with pytest.raises(SqlExecutionError, match="build_warehouse"):
        executor.execute("SELECT 1")


def test_query_timeout(guard_policy: GuardPolicy, warehouse_path: Path) -> None:
    executor = ReadOnlyExecutor(warehouse_path, guard_policy, timeout_ms=50)
    with pytest.raises(QueryTimeoutError):
        executor.execute(
            "SELECT COUNT(*) FROM fact_order a CROSS JOIN fact_order b "
            "CROSS JOIN fact_order c CROSS JOIN fact_order d"
        )
