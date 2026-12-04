"""RAG ingestion, BM25 retrieval and ACL filtering."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import PROJECT_ROOT
from app.db.models import DataSource
from app.rag.ingest import build_all_documents, build_query_example_documents
from app.rag.repository import RagRepository
from app.rag.retrieval import load_retriever
from app.semantic.catalog import SemanticCatalog
from app.semantic.models import SemanticBundle

SEMANTIC_DIR = PROJECT_ROOT / "app" / "semantic"


async def test_ingest_and_retrieve_semantic_documents(
    seeded_session: AsyncSession,
    semantic_bundle: SemanticBundle,
    catalog: SemanticCatalog,
) -> None:
    source = (
        await seeded_session.execute(select(DataSource).where(DataSource.name == "local_duckdb"))
    ).scalar_one()
    documents = build_all_documents(
        semantic_dir=SEMANTIC_DIR,
        docs_root=PROJECT_ROOT,
        include_docs=False,
    )
    assert len(documents) == (
        len(semantic_bundle.metrics)
        + len(semantic_bundle.glossary)
        + len(semantic_bundle.warehouse.tables)
        + len(build_query_example_documents())
    )

    repository = RagRepository(seeded_session)
    stats = await repository.ingest(documents, data_source_id=source.id)
    await seeded_session.commit()
    assert stats.created == len(documents)
    assert stats.updated == 0

    retriever = await load_retriever(seeded_session, catalog)
    assert retriever.size > 0

    finance_hits = retriever.search(
        "退款率是多少",
        roles=["finance"],
        data_source_id=source.id,
        top_k=8,
    )
    assert any(
        hit.source_type == "metric" and hit.source_id == "refund_rate" for hit in finance_hits
    )

    operations_hits = retriever.search(
        "退款率是多少",
        roles=["operations"],
        data_source_id=source.id,
        top_k=8,
    )
    assert not any(
        hit.source_type == "metric" and hit.source_id == "refund_rate" for hit in operations_hits
    )

    gmv_hits = retriever.search(
        "2025 年各渠道 GMV 是多少",
        roles=["finance"],
        data_source_id=source.id,
        top_k=5,
    )
    assert gmv_hits
    assert gmv_hits[0].source_type in {"metric", "query_example"}

    assert (
        retriever.search(
            "今天天气怎么样",
            roles=["finance"],
            data_source_id=source.id,
            top_k=5,
        )
        == []
    )


async def test_ingest_is_idempotent(
    seeded_session: AsyncSession,
    semantic_bundle: SemanticBundle,
) -> None:
    source = (
        await seeded_session.execute(select(DataSource).where(DataSource.name == "local_duckdb"))
    ).scalar_one()
    documents = build_all_documents(
        semantic_dir=SEMANTIC_DIR,
        docs_root=PROJECT_ROOT,
        include_docs=False,
    )
    repository = RagRepository(seeded_session)
    await repository.ingest(documents, data_source_id=source.id)
    await seeded_session.commit()

    second = await repository.ingest(documents, data_source_id=source.id)
    await seeded_session.commit()
    assert second.created == 0
    assert second.updated == 0
    assert second.skipped == len(documents)
