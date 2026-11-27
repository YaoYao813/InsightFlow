"""Semantic YAML → PostgreSQL(metadata) sync."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.init import seed
from app.db.models import (
    ColumnCatalog,
    ColumnMaskPolicy,
    DataSource,
    GlossaryTerm,
    JoinRelation,
    MetricDefinition,
    MetricDimension,
    TableCatalog,
)
from app.semantic.loader import sync_bundle
from app.semantic.models import SemanticBundle


async def _count(session: AsyncSession, model) -> int:  # noqa: ANN001
    return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def test_sync_populates_metadata(
    seeded_session: AsyncSession,
    semantic_bundle: SemanticBundle,
) -> None:
    session = seeded_session
    assert await _count(session, MetricDefinition) == len(semantic_bundle.metrics)
    assert await _count(session, GlossaryTerm) == len(semantic_bundle.glossary)
    assert await _count(session, JoinRelation) == len(semantic_bundle.joins)
    assert await _count(session, TableCatalog) == len(semantic_bundle.warehouse.tables)

    expected_columns = sum(
        len(table.columns) for table in semantic_bundle.warehouse.tables.values()
    )
    assert await _count(session, ColumnCatalog) == expected_columns

    source = (
        await session.execute(select(DataSource).where(DataSource.name == "local_duckdb"))
    ).scalar_one()
    assert source.is_read_only is True

    gmv = (
        await session.execute(select(MetricDefinition).where(MetricDefinition.name == "gmv"))
    ).scalar_one()
    dimensions = list(
        (
            await session.execute(
                select(MetricDimension).where(MetricDimension.metric_id == gmv.id)
            )
        ).scalars()
    )
    assert len(dimensions) == len(semantic_bundle.metrics["gmv"].dimensions)
    assert {item.dimension_name for item in dimensions} >= {"channel", "category", "date"}


async def test_sync_is_idempotent(
    seeded_session: AsyncSession,
    semantic_bundle: SemanticBundle,
) -> None:
    session = seeded_session
    stats = await sync_bundle(session, semantic_bundle)
    await session.commit()

    assert stats.metrics_created == 0
    assert stats.tables_created == 0
    assert stats.metrics_updated == len(semantic_bundle.metrics)
    assert await _count(session, MetricDefinition) == len(semantic_bundle.metrics)
    assert await _count(session, GlossaryTerm) == len(semantic_bundle.glossary)


async def test_demo_column_masks_seed_after_semantic_sync(
    seeded_session: AsyncSession,
) -> None:
    """Re-running seed after catalog sync installs demo PII masks."""
    result = await seed(seeded_session, demo_password="test-password")
    await seeded_session.commit()
    assert result.counts["column_masks"] >= 2
    assert await _count(seeded_session, ColumnMaskPolicy) >= 2
