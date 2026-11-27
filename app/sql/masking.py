"""Column masking rewritten into the SQL projection list.

Masking happens before execution, so plaintext PII never reaches the API/audit
layers. Policies come from trusted `column_mask_policy` rows, not user input.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from app.core.errors import SqlExecutionError

SUPPORTED_MASK_TYPES = frozenset({"full", "partial", "hash"})


@dataclass(frozen=True)
class MaskRule:
    table_name: str
    column_name: str
    mask_type: str = "full"
    config: dict[str, Any] = field(default_factory=dict)


def _cte_names(expression: exp.Expression) -> set[str]:
    return {cte.alias_or_name.lower() for cte in expression.find_all(exp.CTE) if cte.alias_or_name}


def _build_mask_expression(
    column: exp.Column,
    rule: MaskRule,
    dialect: str,
) -> exp.Expression:
    if rule.mask_type not in SUPPORTED_MASK_TYPES:
        raise SqlExecutionError(f"unsupported mask type {rule.mask_type!r}")
    column_sql = column.sql(dialect=dialect)
    if rule.mask_type == "full":
        expression_sql = "'***'"
    elif rule.mask_type == "hash":
        expression_sql = f"LEFT(SHA256(CAST({column_sql} AS VARCHAR)), 12)"
    else:
        prefix = int(rule.config.get("prefix", 3))
        suffix = int(rule.config.get("suffix", 4))
        stars = str(rule.config.get("mask_char", "*")) * int(rule.config.get("stars", 4))
        if not 0 <= prefix <= 20 or not 0 <= suffix <= 20:
            raise SqlExecutionError("mask prefix/suffix must be between 0 and 20")
        expression_sql = (
            f"SUBSTR(CAST({column_sql} AS VARCHAR), 1, {prefix})"
            f" || '{stars}' || "
            f"RIGHT(CAST({column_sql} AS VARCHAR), {suffix})"
        )
    try:
        return sqlglot.parse_one(expression_sql, read=dialect)
    except SqlglotError as exc:
        raise SqlExecutionError(f"invalid mask expression: {exc}") from exc


def _resolve_rule(
    column: exp.Column,
    rule_map: dict[tuple[str, str], MaskRule],
    alias_map: dict[str, set[str]],
    query_tables: set[str],
) -> MaskRule | None:
    column_name = column.name.lower()
    qualifier = (column.table or "").lower()
    if qualifier:
        candidates = alias_map.get(qualifier, {qualifier})
        for table in candidates:
            rule = rule_map.get((table, column_name))
            if rule is not None:
                return rule
        return None
    for table in query_tables:
        rule = rule_map.get((table, column_name))
        if rule is not None:
            return rule
    return None


def apply_masking(
    expression: exp.Expression,
    rules: Sequence[MaskRule],
    *,
    dialect: str = "duckdb",
) -> exp.Expression:
    """Replace masked columns in every SELECT projection with mask expressions.

    `SELECT *` over a table with mask rules fails closed: expanding stars without
    catalog information could silently leak the plaintext column.
    """
    if not rules:
        return expression

    rule_map = {(rule.table_name.lower(), rule.column_name.lower()): rule for rule in rules}
    cte_names = _cte_names(expression)
    alias_map: dict[str, set[str]] = {}
    query_tables: set[str] = set()
    for table in expression.find_all(exp.Table):
        name = table.name.lower()
        if not name or (name in cte_names and not table.db):
            continue
        query_tables.add(name)
        alias = table.alias_or_name.lower() if table.alias_or_name else name
        alias_map.setdefault(alias, set()).add(name)

    masked_tables = {table for (table, _column) in rule_map if table in query_tables}

    def _is_star(projection: exp.Expression) -> bool:
        if isinstance(projection, exp.Star):
            return True
        return isinstance(projection, exp.Column) and isinstance(projection.this, exp.Star)

    if masked_tables:
        for select in expression.find_all(exp.Select):
            if any(_is_star(projection) for projection in select.expressions):
                raise SqlExecutionError(
                    "SELECT * is not allowed when column masking applies; "
                    "list the required columns explicitly"
                )

    for select in list(expression.find_all(exp.Select)):
        projections = list(select.expressions)
        rewritten: list[exp.Expression] = []
        for projection in projections:
            bare_column = projection if isinstance(projection, exp.Column) else None
            if bare_column is not None:
                rule = _resolve_rule(bare_column, rule_map, alias_map, query_tables)
                if rule is not None:
                    masked = _build_mask_expression(bare_column, rule, dialect)
                    rewritten.append(
                        exp.Alias(
                            this=masked,
                            alias=exp.to_identifier(bare_column.name),
                        )
                    )
                    continue
            for column in list(projection.find_all(exp.Column)):
                rule = _resolve_rule(column, rule_map, alias_map, query_tables)
                if rule is None:
                    continue
                column.replace(_build_mask_expression(column, rule, dialect))
            rewritten.append(projection)
        select.set("expressions", rewritten)
    return expression
