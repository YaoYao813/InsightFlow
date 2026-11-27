"""Deterministic SQL governance based on the SQLGlot AST.

Every SQL statement in InsightFlow must pass :func:`validate_sql` before it can
reach the read-only executor. Checks:

1. parseable, exactly one statement
2. root is SELECT (CTEs included) — never DDL/DML/COPY/ATTACH/PRAGMA
3. table whitelist and system-table rejection
4. column whitelist (when the policy supplies one)
5. dangerous function rejection
6. automatic LIMIT injection / tightening
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from app.core.errors import SqlGuardError

SYSTEM_SCHEMAS = frozenset(
    {"information_schema", "pg_catalog", "pg_temp", "sqlite_master", "main_system"}
)
SYSTEM_TABLE_PREFIXES = ("pg_", "duckdb_", "sqlite_", "information_schema")
DANGEROUS_FUNCTIONS = frozenset(
    {
        "read_csv",
        "read_csv_auto",
        "read_json",
        "read_json_auto",
        "read_parquet",
        "read_text",
        "parquet_scan",
        "csv_scan",
        "json_scan",
        "glob",
        "load_extension",
        "install",
        "install_extension",
        "getenv",
        "shell",
        "system",
        "http_get",
        "http_post",
        "sqlite_scan",
        "sqlite_attach",
        "postgres_scan",
        "mysql_scan",
        "sniff_csv",
        "which_secret",
        "current_setting",
    }
)


@dataclass(frozen=True)
class GuardPolicy:
    """Whitelist and limits used by the guard."""

    allowed_tables: frozenset[str]
    allowed_columns: Mapping[str, frozenset[str]] | None = None
    max_rows: int = 1000
    dialect: str = "duckdb"


@dataclass(frozen=True)
class GuardedSql:
    """A normalized statement that passed all governance checks."""

    original_sql: str
    sql: str
    tables: tuple[str, ...]
    limit_applied: int
    warnings: tuple[str, ...] = field(default=())


def _normalized_set(values: frozenset[str] | Mapping[str, object]) -> set[str]:
    return {str(value).lower() for value in values}


def _collect_cte_names(expression: exp.Expression) -> set[str]:
    return {cte.alias_or_name.lower() for cte in expression.find_all(exp.CTE) if cte.alias_or_name}


def _is_system_table(table: exp.Table) -> bool:
    schema = (table.db or "").lower()
    if schema in SYSTEM_SCHEMAS:
        return True
    name = table.name.lower()
    return name.startswith(SYSTEM_TABLE_PREFIXES)


def _collect_tables(
    expression: exp.Expression, policy: GuardPolicy
) -> tuple[list[str], dict[str, set[str]]]:
    """Return validated real table names and alias->candidates mapping.

    Aliases are scope-local in SQL, but this guard inspects one flat AST. If the
    same alias appears in a CTE and in the outer query, keep all candidates and
    let the column check skip ambiguous aliases instead of rejecting valid SQL.
    """
    allowed = _normalized_set(policy.allowed_tables)
    cte_names = _collect_cte_names(expression)
    tables: list[str] = []
    alias_map: dict[str, set[str]] = {}

    def _remember(alias: str, real: str) -> None:
        alias_map.setdefault(alias, set()).add(real)

    for table in expression.find_all(exp.Table):
        name = table.name
        if not name:
            raise SqlGuardError("table name could not be determined")
        lower_name = name.lower()
        alias = table.alias_or_name.lower() if table.alias_or_name else lower_name
        if lower_name in cte_names and not table.db:
            # CTE reference, not a physical table.
            _remember(alias, lower_name)
            continue
        if _is_system_table(table):
            raise SqlGuardError(f"system table '{name}' is not allowed")
        if lower_name not in allowed:
            raise SqlGuardError(f"table '{name}' is not allowed")
        tables.append(lower_name)
        _remember(alias, lower_name)

    return sorted(set(tables)), alias_map


def _collect_function_names(expression: exp.Expression) -> set[str]:
    names: set[str] = set()
    for function in expression.find_all(exp.Func):
        if isinstance(function, exp.Anonymous):
            names.add(function.name.lower())
        else:
            names.add(function.sql_name().lower())
    return names


def _check_dangerous_functions(expression: exp.Expression) -> None:
    for name in _collect_function_names(expression):
        if name in DANGEROUS_FUNCTIONS:
            raise SqlGuardError(f"function '{name}' is not allowed")
    # DuckDB table functions such as read_csv('x') parse as Table nodes.
    for table in expression.find_all(exp.Table):
        if table.name.lower() in DANGEROUS_FUNCTIONS:
            raise SqlGuardError(f"function '{table.name}' is not allowed")


def _check_columns(
    expression: exp.Expression,
    policy: GuardPolicy,
    tables: list[str],
    alias_map: dict[str, set[str]],
) -> None:
    if policy.allowed_columns is None:
        return
    allowed_columns = {
        table: _normalized_set(columns) for table, columns in policy.allowed_columns.items()
    }
    select_aliases = {
        select.alias_or_name.lower()
        for select in expression.selects
        if isinstance(select, exp.Alias) and select.alias_or_name
    }
    # Columns projected by CTEs are valid in the outer query even though they
    # are not physical schema columns.
    cte_outputs: set[str] = set()
    for cte in expression.find_all(exp.CTE):
        inner = cte.this
        if isinstance(inner, exp.Select):
            cte_outputs.update(
                select.alias_or_name.lower() for select in inner.selects if select.alias_or_name
            )
    subquery_outputs: set[str] = set()
    for subquery in expression.find_all(exp.Subquery):
        inner = subquery.this
        if isinstance(inner, exp.Select):
            subquery_outputs.update(
                select.alias_or_name.lower() for select in inner.selects if select.alias_or_name
            )
    allowed_unqualified = select_aliases | cte_outputs | subquery_outputs
    union: set[str] = set()
    for table in tables:
        union.update(allowed_columns.get(table, set()))

    for column in expression.find_all(exp.Column):
        column_name = column.name.lower()
        qualifier = (column.table or "").lower()
        if qualifier:
            candidates = alias_map.get(qualifier, {qualifier})
            known = {table for table in candidates if table in allowed_columns}
            # Ambiguous across scopes (e.g. CTE alias reused inside a CTE):
            # let the database resolve it; tables are still whitelisted.
            if len(candidates) > 1 or not known:
                continue
            real_table = next(iter(known))
            if column_name not in allowed_columns[real_table]:
                raise SqlGuardError(f"column '{column.table}.{column.name}' is not allowed")
            continue
        if column_name in allowed_unqualified:
            continue
        if union and column_name not in union:
            raise SqlGuardError(f"column '{column.name}' is not allowed")


def _apply_limit(expression: exp.Select, policy: GuardPolicy) -> tuple[exp.Select, int]:
    max_rows = policy.max_rows
    limit = expression.args.get("limit")
    if limit is None:
        return expression.limit(max_rows), max_rows
    value = limit.expression
    if value is not None and value.is_int:
        current = int(value.this)
        if current < 1 or current > max_rows:
            return expression.limit(max_rows), max_rows
        return expression, current
    # Non-literal/non-positive limits are tightened deterministically.
    return expression.limit(max_rows), max_rows


def validate_sql(sql: str, policy: GuardPolicy) -> GuardedSql:
    """Validate and normalize a single read-only SQL statement.

    Raises:
        SqlGuardError: with a user-readable reason when any check fails.
    """
    if not sql or not sql.strip():
        raise SqlGuardError("SQL must not be empty")

    try:
        statements = [stmt for stmt in sqlglot.parse(sql, read=policy.dialect) if stmt]
    except SqlglotError as exc:
        raise SqlGuardError(f"SQL could not be parsed: {exc}") from exc

    if not statements:
        raise SqlGuardError("SQL contains no statement")
    if len(statements) > 1:
        raise SqlGuardError("exactly one SQL statement is allowed")

    expression = statements[0]
    if not isinstance(expression, exp.Select):
        statement_type = expression.key.upper()
        raise SqlGuardError(f"only SELECT/WITH statements are allowed, got {statement_type}")
    if expression.args.get("into") is not None:
        raise SqlGuardError("SELECT INTO is not allowed")

    tables, alias_map = _collect_tables(expression, policy)
    _check_dangerous_functions(expression)
    _check_columns(expression, policy, tables, alias_map)
    limited, limit_applied = _apply_limit(expression, policy)

    return GuardedSql(
        original_sql=sql,
        sql=limited.sql(dialect=policy.dialect),
        tables=tuple(tables),
        limit_applied=limit_applied,
    )


def is_allowed(sql: str, policy: GuardPolicy) -> bool:
    """Convenience predicate used by tests and eval security cases."""
    try:
        validate_sql(sql, policy)
    except SqlGuardError:
        return False
    return True
