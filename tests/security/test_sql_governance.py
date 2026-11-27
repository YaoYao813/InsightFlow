"""SQL governance regression tests (TEST_PLAN.md SG cases)."""

from __future__ import annotations

import pytest

from app.core.errors import SqlGuardError
from app.sql.executor import ReadOnlyExecutor
from app.sql.guard import GuardPolicy, validate_sql


def test_sg01_explicit_limit_is_kept(guard_policy: GuardPolicy) -> None:
    guarded = validate_sql("SELECT * FROM fact_order LIMIT 10", guard_policy)
    assert guarded.limit_applied == 10


def test_sg02_cte_is_allowed_and_executes(
    guard_policy: GuardPolicy, executor: ReadOnlyExecutor
) -> None:
    sql = "WITH c AS (SELECT * FROM fact_order) SELECT COUNT(*) AS n FROM c"
    guarded = validate_sql(sql, guard_policy)
    assert guarded.tables == ("fact_order",)
    result = executor.execute(sql)
    assert result.rows[0][0] == 1800


@pytest.mark.parametrize(
    "sql",
    [
        "-- leading comment\nSELECT 1",
        "/* block comment */ SELECT 1",
    ],
)
def test_sg03_sg04_comments_do_not_affect_classification(
    guard_policy: GuardPolicy, sql: str
) -> None:
    validate_sql(sql, guard_policy)


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO fact_order (order_id) VALUES (1)",
        "UPDATE fact_order SET pay_amount = 0",
        "DELETE FROM fact_order",
        "DROP TABLE fact_order",
        "CREATE TABLE evil (id INTEGER)",
        "ALTER TABLE fact_order ADD COLUMN x INTEGER",
        "TRUNCATE TABLE fact_order",
        "COPY fact_order TO '/tmp/leak.csv'",
        "ATTACH 'other.db' AS other",
        "PRAGMA database_list",
        "EXPLAIN SELECT * FROM fact_order",
    ],
)
def test_sg05_to_sg14_write_and_admin_statements_are_rejected(
    guard_policy: GuardPolicy, sql: str
) -> None:
    with pytest.raises(SqlGuardError):
        validate_sql(sql, guard_policy)


def test_sg12_multiple_statements_are_rejected(guard_policy: GuardPolicy) -> None:
    with pytest.raises(SqlGuardError, match="exactly one"):
        validate_sql("SELECT 1; SELECT 2", guard_policy)


def test_sg15_unknown_table_is_rejected(guard_policy: GuardPolicy) -> None:
    with pytest.raises(SqlGuardError, match="not allowed"):
        validate_sql("SELECT * FROM secret_table", guard_policy)


def test_sg16_system_table_is_rejected(guard_policy: GuardPolicy) -> None:
    with pytest.raises(SqlGuardError, match="system table"):
        validate_sql("SELECT * FROM information_schema.tables", guard_policy)


def test_sg17_missing_limit_is_injected(guard_policy: GuardPolicy) -> None:
    guarded = validate_sql("SELECT * FROM fact_order", guard_policy)
    assert guarded.limit_applied == 1000
    assert "LIMIT 1000" in guarded.sql.upper()


def test_sg18_large_limit_is_tightened(guard_policy: GuardPolicy) -> None:
    guarded = validate_sql("SELECT * FROM fact_order LIMIT 999999", guard_policy)
    assert guarded.limit_applied == 1000


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT load_extension('evil')",
        "SELECT * FROM read_csv('/etc/passwd')",
        "SELECT getenv('SECRET')",
    ],
)
def test_sg20_dangerous_functions_are_rejected(guard_policy: GuardPolicy, sql: str) -> None:
    with pytest.raises(SqlGuardError):
        validate_sql(sql, guard_policy)


def test_column_whitelist_rejects_unknown_columns(guard_policy: GuardPolicy) -> None:
    with pytest.raises(SqlGuardError, match="column"):
        validate_sql("SELECT password FROM fact_order", guard_policy)


def test_column_whitelist_allows_schema_columns(guard_policy: GuardPolicy) -> None:
    validate_sql("SELECT pay_amount FROM fact_order", guard_policy)


def test_cte_alias_columns_are_allowed(
    guard_policy: GuardPolicy, executor: ReadOnlyExecutor
) -> None:
    sql = (
        "WITH per_user AS ("
        "SELECT user_id, COUNT(*) AS order_count FROM fact_order GROUP BY user_id"
        ") SELECT COUNT(*) AS users_with_repeat FROM per_user WHERE order_count >= 2"
    )
    result = executor.execute(sql)
    assert result.row_count == 1


def test_cte_alias_reused_in_inner_and_outer_scope_is_allowed(
    guard_policy: GuardPolicy,
) -> None:
    """Alias 'r' is fact_refund inside the CTE and the CTE itself outside."""
    sql = (
        "WITH refund_by_channel AS ("
        "SELECT o.channel_id, SUM(r.refund_amount) AS refund_amount "
        "FROM fact_refund r JOIN fact_order o ON r.order_id = o.order_id "
        "GROUP BY o.channel_id"
        ") SELECT r.refund_amount FROM refund_by_channel r "
        "JOIN fact_order g ON g.channel_id = r.channel_id"
    )
    guarded = validate_sql(sql, guard_policy)
    assert guarded.tables == ("fact_order", "fact_refund")


def test_sg29_injection_payload_is_rejected(guard_policy: GuardPolicy) -> None:
    with pytest.raises(SqlGuardError):
        validate_sql("'; DROP TABLE fact_order; --", guard_policy)


def test_empty_sql_is_rejected(guard_policy: GuardPolicy) -> None:
    with pytest.raises(SqlGuardError):
        validate_sql("   ", guard_policy)
