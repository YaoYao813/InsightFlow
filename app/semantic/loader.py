"""Load semantic YAML, validate it, and sync to PostgreSQL metadata.

Usage:
    python -m app.semantic.loader --validate
    python -m app.semantic.loader --validate --sync
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import SemanticValidationError
from app.core.logging import get_logger, setup_logging
from app.db.models import (
    ColumnCatalog,
    DataSource,
    GlossaryTerm,
    JoinRelation,
    MetricDefinition,
    MetricDimension,
    TableCatalog,
)
from app.db.session import dispose_engine, get_sessionmaker
from app.semantic.models import (
    BUILTIN_ROLES,
    SemanticBundle,
    WarehouseSchema,
)
from app.semantic.validator import validate_bundle

logger = get_logger(__name__)


@dataclass
class SyncStats:
    """Counts produced by one semantic sync."""

    data_source: str
    tables_created: int = 0
    tables_updated: int = 0
    columns_created: int = 0
    metrics_created: int = 0
    metrics_updated: int = 0
    glossary_upserted: int = 0
    joins_upserted: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "data_source": self.data_source,
            "tables_created": self.tables_created,
            "tables_updated": self.tables_updated,
            "columns_created": self.columns_created,
            "metrics_created": self.metrics_created,
            "metrics_updated": self.metrics_updated,
            "glossary_upserted": self.glossary_upserted,
            "joins_upserted": self.joins_upserted,
        }


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise SemanticValidationError([f"missing semantic file: {path}"])
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise SemanticValidationError([f"{path.name}: invalid YAML: {exc}"]) from exc
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise SemanticValidationError([f"{path.name}: top level must be a mapping"])
    return loaded


def _format_model_errors(exc: ValidationError) -> list[str]:
    messages: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"])
        messages.append(f"{location}: {error['msg']}")
    return messages


def load_bundle(semantic_dir: Path | str) -> SemanticBundle:
    """Parse all semantic YAML into a typed bundle (no semantic rule checks)."""
    base = Path(semantic_dir)
    schema_raw = _read_yaml(base / "schema" / "warehouse.yaml")

    metrics: dict[str, Any] = {}
    metrics_dir = base / "metrics"
    if not metrics_dir.exists():
        raise SemanticValidationError([f"missing metrics directory: {metrics_dir}"])
    for path in sorted(metrics_dir.glob("*.yaml")):
        raw = _read_yaml(path)
        section = raw.get("metrics")
        if not isinstance(section, dict):
            raise SemanticValidationError([f"{path.name}: missing 'metrics' mapping"])
        for name, spec in section.items():
            if name in metrics:
                raise SemanticValidationError([f"duplicate metric {name!r} in {path.name}"])
            metrics[name] = spec

    glossary_raw = _read_yaml(base / "glossary.yaml")
    joins_raw = _read_yaml(base / "joins.yaml")
    terms = glossary_raw.get("terms", [])
    joins = joins_raw.get("joins", [])
    if not isinstance(terms, list):
        raise SemanticValidationError(["glossary.yaml: 'terms' must be a list"])
    if not isinstance(joins, list):
        raise SemanticValidationError(["joins.yaml: 'joins' must be a list"])

    payload = {
        "schema": schema_raw,
        "metrics": metrics,
        "glossary": terms,
        "joins": joins,
    }
    try:
        return SemanticBundle.model_validate(payload)
    except ValidationError as exc:
        raise SemanticValidationError(_format_model_errors(exc)) from exc


def load_validated_bundle(
    semantic_dir: Path | str,
    known_roles: frozenset[str] = BUILTIN_ROLES,
) -> SemanticBundle:
    """Parse and rule-validate the semantic layer; raise on any error."""
    bundle = load_bundle(semantic_dir)
    errors = validate_bundle(bundle, known_roles)
    if errors:
        raise SemanticValidationError(errors)
    return bundle


def schema_from_bundle(bundle: SemanticBundle) -> WarehouseSchema:
    """Expose the typed warehouse schema."""
    return bundle.warehouse


async def sync_bundle(session: AsyncSession, bundle: SemanticBundle) -> SyncStats:
    """Upsert semantic definitions into the metadata database.

    The caller owns the transaction (commit/rollback).
    """
    schema = bundle.warehouse
    spec = schema.data_source
    if not spec.is_read_only:
        raise SemanticValidationError(
            ["data_source.is_read_only must be true; InsightFlow never writes OLAP"]
        )

    stats = SyncStats(data_source=spec.name)
    source = (
        await session.execute(select(DataSource).where(DataSource.name == spec.name))
    ).scalar_one_or_none()
    if source is None:
        source = DataSource(
            name=spec.name,
            type=spec.type,
            dialect=spec.dialect,
            connection_secret_ref=spec.connection_secret_ref,
            is_read_only=True,
            status="active",
        )
        session.add(source)
        await session.flush()
    else:
        source.type = spec.type
        source.dialect = spec.dialect
        source.connection_secret_ref = spec.connection_secret_ref
        source.is_read_only = True

    table_ids: dict[str, Any] = {}
    for table_name, table in schema.tables.items():
        catalog = (
            await session.execute(
                select(TableCatalog).where(
                    TableCatalog.data_source_id == source.id,
                    TableCatalog.schema_name == "main",
                    TableCatalog.table_name == table_name,
                )
            )
        ).scalar_one_or_none()
        if catalog is None:
            catalog = TableCatalog(
                data_source_id=source.id,
                schema_name="main",
                table_name=table_name,
                description=table.description,
                is_allowed=table.allowed,
            )
            session.add(catalog)
            await session.flush()
            stats.tables_created += 1
        else:
            catalog.description = table.description
            catalog.is_allowed = table.allowed
            stats.tables_updated += 1
        table_ids[table_name] = catalog.id

        existing_columns = {
            column.column_name: column
            for column in (
                await session.execute(
                    select(ColumnCatalog).where(ColumnCatalog.table_id == catalog.id)
                )
            ).scalars()
        }
        for column_name, column in table.columns.items():
            row = existing_columns.get(column_name)
            if row is None:
                session.add(
                    ColumnCatalog(
                        table_id=catalog.id,
                        column_name=column_name,
                        data_type=column.data_type,
                        nullable=column.nullable,
                        is_pii=column.pii,
                        description=column.description or None,
                        is_allowed=column.allowed,
                    )
                )
                stats.columns_created += 1
            else:
                row.data_type = column.data_type
                row.nullable = column.nullable
                row.is_pii = column.pii
                row.description = column.description or None
                row.is_allowed = column.allowed

    for metric_name, metric in bundle.metrics.items():
        definition = (
            await session.execute(
                select(MetricDefinition).where(MetricDefinition.name == metric_name)
            )
        ).scalar_one_or_none()
        if definition is None:
            definition = MetricDefinition(name=metric_name)
            session.add(definition)
            stats.metrics_created += 1
        else:
            stats.metrics_updated += 1
        definition.display_name = metric.display_name
        definition.description = metric.description
        definition.sql_expression = metric.sql_expression
        definition.source_table = metric.source_table
        definition.default_time_column = metric.default_time_column
        definition.owner = metric.owner
        definition.access_roles = list(metric.access_roles)
        definition.status = metric.status
        definition.version = metric.version
        await session.flush()

        existing_dimensions = {
            dimension.dimension_name: dimension
            for dimension in (
                await session.execute(
                    select(MetricDimension).where(MetricDimension.metric_id == definition.id)
                )
            ).scalars()
        }
        for dimension_name, column_ref in bundle.metric_dimensions(metric_name):
            row = existing_dimensions.pop(dimension_name, None)
            if row is None:
                session.add(
                    MetricDimension(
                        metric_id=definition.id,
                        dimension_name=dimension_name,
                        column_ref=column_ref,
                    )
                )
            else:
                row.column_ref = column_ref
        for stale in existing_dimensions.values():
            await session.delete(stale)

    for term in bundle.glossary:
        row = (
            await session.execute(select(GlossaryTerm).where(GlossaryTerm.term == term.term))
        ).scalar_one_or_none()
        if row is None:
            row = GlossaryTerm(term=term.term)
            session.add(row)
        row.synonyms = list(term.synonyms)
        row.definition = term.definition
        row.examples = term.examples
        row.owner = term.owner
        row.status = term.status
        stats.glossary_upserted += 1

    for join in bundle.joins:
        row = (
            await session.execute(
                select(JoinRelation).where(
                    JoinRelation.left_table == join.left_table,
                    JoinRelation.right_table == join.right_table,
                    JoinRelation.condition == join.condition,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            row = JoinRelation(
                left_table=join.left_table,
                right_table=join.right_table,
                condition=join.condition,
            )
            session.add(row)
        row.join_type = join.join_type
        row.cardinality = join.cardinality
        row.is_default = join.is_default
        row.description = join.description
        stats.joins_upserted += 1

    await session.flush()
    return stats


async def _sync(semantic_dir: Path) -> SyncStats:
    bundle = load_validated_bundle(semantic_dir)
    factory = get_sessionmaker()
    try:
        async with factory() as session:
            stats = await sync_bundle(session, bundle)
            await session.commit()
            return stats
    finally:
        await dispose_engine()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate/sync the semantic layer")
    parser.add_argument("--dir", type=Path, default=None, help="semantic directory")
    parser.add_argument("--validate", action="store_true", help="validate YAML (default)")
    parser.add_argument("--sync", action="store_true", help="sync to PostgreSQL")
    args = parser.parse_args(argv)
    setup_logging()

    semantic_dir = args.dir or get_settings().semantic_dir
    try:
        bundle = load_bundle(semantic_dir)
        errors = validate_bundle(bundle)
        if errors:
            print("Semantic validation failed:", file=sys.stderr)
            for error in errors:
                print(f"  - {error}", file=sys.stderr)
            return 2
        summary = (
            f"Semantic OK: {len(bundle.metrics)} metrics, "
            f"{len(bundle.warehouse.tables)} tables, "
            f"{len(bundle.glossary)} glossary terms, {len(bundle.joins)} joins"
        )
        print(summary)
        if args.sync:
            stats = asyncio.run(_sync(semantic_dir))
            print(f"Synced: {stats.as_dict()}")
    except SemanticValidationError as exc:
        print("Semantic validation failed:", file=sys.stderr)
        for error in exc.errors:
            print(f"  - {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
