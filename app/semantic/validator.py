"""Deterministic validation for the semantic layer.

Errors are collected (not fail-fast) so a single CLI run reports everything.
"""

from __future__ import annotations

import re

from app.semantic.models import (
    BUILTIN_ROLES,
    METRIC_STATUSES,
    SemanticBundle,
    WarehouseSchema,
)

_METRIC_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")


def _split_ref(column_ref: str) -> tuple[str, str] | None:
    if "." not in column_ref:
        return None
    table, column = column_ref.split(".", 1)
    if not table or not column:
        return None
    return table, column


def validate_schema(schema: WarehouseSchema) -> list[str]:
    """Validate tables, columns and the dimension catalog."""
    errors: list[str] = []
    if not schema.data_source.is_read_only:
        errors.append("schema.data_source.is_read_only must be true (read-only invariant)")
    if not schema.tables:
        errors.append("schema.tables must not be empty")

    for table_name, table in schema.tables.items():
        if not table.columns:
            errors.append(f"schema.tables.{table_name}.columns must not be empty")
        if table_name.startswith(("pg_", "duckdb_", "information_schema", "sqlite_")):
            errors.append(f"schema.tables.{table_name} looks like a system table")

    for dimension, ref in schema.dimensions.items():
        parsed = _split_ref(ref)
        if parsed is None:
            errors.append(f"schema.dimensions.{dimension} must be 'table.column', got {ref!r}")
            continue
        table_name, column_name = parsed
        table = schema.tables.get(table_name)
        if table is None:
            errors.append(f"schema.dimensions.{dimension} references unknown table {table_name}")
        elif column_name not in table.columns:
            errors.append(f"schema.dimensions.{dimension} references unknown column {ref}")
    return errors


def validate_bundle(
    bundle: SemanticBundle,
    known_roles: frozenset[str] = BUILTIN_ROLES,
) -> list[str]:
    """Return all semantic-layer validation errors (empty means valid)."""
    errors = validate_schema(bundle.warehouse)
    schema = bundle.warehouse

    if not bundle.metrics:
        errors.append("metrics must not be empty")
    for name, metric in bundle.metrics.items():
        prefix = f"metrics.{name}"
        if not _METRIC_NAME_RE.match(name):
            errors.append(f"{prefix}: name must match ^[a-z][a-z0-9_]{{1,63}}$")
        if not metric.display_name.strip():
            errors.append(f"{prefix}: display_name is required")
        if not metric.description.strip():
            errors.append(f"{prefix}: description is required (metric semantics)")
        if not metric.sql_expression.strip():
            errors.append(f"{prefix}: sql_expression is required")
        if not metric.owner or not metric.owner.strip():
            errors.append(f"{prefix}: owner is required")
        if metric.status not in METRIC_STATUSES:
            errors.append(f"{prefix}: status must be one of {sorted(METRIC_STATUSES)}")
        if not metric.access_roles:
            errors.append(f"{prefix}: access_roles must not be empty")
        unknown_roles = sorted(set(metric.access_roles) - known_roles)
        if unknown_roles:
            errors.append(f"{prefix}: unknown access_roles {unknown_roles}")
        if metric.version < 1:
            errors.append(f"{prefix}: version must be >= 1")

        source = schema.tables.get(metric.source_table)
        if source is None:
            errors.append(f"{prefix}: source_table {metric.source_table!r} not in schema")
        elif metric.default_time_column:
            if metric.default_time_column not in source.columns:
                errors.append(
                    f"{prefix}: default_time_column {metric.default_time_column!r} "
                    f"not in {metric.source_table}"
                )

        for dimension in metric.dimensions:
            if dimension not in schema.dimensions:
                errors.append(f"{prefix}: unknown dimension {dimension!r}")

    seen_terms: set[str] = set()
    for term in bundle.glossary:
        key = term.term.strip().lower()
        if not key:
            errors.append("glossary: term must not be empty")
            continue
        if key in seen_terms:
            errors.append(f"glossary: duplicate term {term.term!r}")
        seen_terms.add(key)
        if not term.definition.strip():
            errors.append(f"glossary[{term.term}]: definition is required")

    table_names = set(schema.tables)
    for join in bundle.joins:
        label = f"joins[{join.left_table}->{join.right_table}]"
        if join.left_table not in table_names:
            errors.append(f"{label}: left_table not in schema")
        if join.right_table not in table_names:
            errors.append(f"{label}: right_table not in schema")
        if not join.condition.strip():
            errors.append(f"{label}: condition is required")
        if join.join_type not in {"inner", "left"}:
            errors.append(f"{label}: join_type must be inner or left")

    return errors
