"""Row-level security injection at the SQL AST layer.

Policies are wrapped around every physical table reference, so CTEs and
subqueries cannot bypass them. The guard validates the user SQL first; RLS
rewriting only adds trusted policy fragments.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from app.core.errors import SqlExecutionError


@dataclass(frozen=True)
class RlsRule:
    table_name: str
    filter_expression: str


def _parse_condition(text: str, dialect: str) -> exp.Expression:
    try:
        statements = sqlglot.parse(text, read=dialect)
    except SqlglotError as exc:
        raise SqlExecutionError(f"invalid RLS policy expression: {exc}") from exc
    statements = [statement for statement in statements if statement is not None]
    if len(statements) != 1:
        raise SqlExecutionError("RLS policy must contain exactly one expression")
    condition = statements[0]
    if isinstance(
        condition,
        (
            exp.Select,
            exp.Insert,
            exp.Update,
            exp.Delete,
            exp.Create,
            exp.Drop,
            exp.Command,
        ),
    ):
        raise SqlExecutionError("RLS policy must be a boolean filter expression")
    return condition


def validate_rls_expression(text: str, dialect: str = "duckdb") -> None:
    """Raise SqlExecutionError when a policy expression is not usable."""
    _parse_condition(text, dialect)


def _cte_names(expression: exp.Expression) -> set[str]:
    return {cte.alias_or_name.lower() for cte in expression.find_all(exp.CTE) if cte.alias_or_name}


def apply_rls(
    expression: exp.Expression,
    rules: Sequence[RlsRule],
    *,
    dialect: str = "duckdb",
) -> exp.Expression:
    """Wrap every matching table reference as `(SELECT * FROM t WHERE ...) AS alias`."""
    if not rules:
        return expression

    conditions: dict[str, list[exp.Expression]] = defaultdict(list)
    for rule in rules:
        conditions[rule.table_name.lower()].append(
            _parse_condition(rule.filter_expression, dialect)
        )

    cte_names = _cte_names(expression)
    tables = list(expression.find_all(exp.Table))
    for table in tables:
        name = table.name.lower()
        if not name or (name in cte_names and not table.db):
            continue
        table_conditions = conditions.get(name)
        if not table_conditions:
            continue
        alias = table.alias_or_name or table.name
        inner_table = table.copy()
        inner_table.set("alias", None)
        condition = table_conditions[0].copy()
        for extra in table_conditions[1:]:
            condition = exp.and_(condition, extra.copy())
        subquery = exp.Subquery(
            this=exp.select("*").from_(inner_table).where(condition),
            alias=exp.TableAlias(this=exp.to_identifier(alias)),
        )
        table.replace(subquery)
    return expression
