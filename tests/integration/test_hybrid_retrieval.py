"""Hybrid BM25 + vector retrieval through the real ingestion/repository path."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

pytest.importorskip("chromadb")

from app.core.config import PROJECT_ROOT  # noqa: E402
from app.db.models import DataSource  # noqa: E402
from app.rag.embeddings import HashingEmbedding  # noqa: E402
from app.rag.indexer import index_chunks  # noqa: E402
from app.rag.ingest import build_all_documents  # noqa: E402
from app.rag.repository import RagRepository  # noqa: E402
from app.rag.retrieval import RagRetriever  # noqa: E402
from app.rag.vector_store import ChromaVectorStore  # noqa: E402
from app.semantic.catalog import SemanticCatalog  # noqa: E402
from app.semantic.models import SemanticBundle  # noqa: E402

SEMANTIC_DIR = PROJECT_ROOT / "app" / "semantic"


async def test_hybrid_retrieval_uses_vector_and_bm25(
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
    repository = RagRepository(seeded_session)
    await repository.ingest(documents, data_source_id=source.id)
    await seeded_session.commit()

    records = await repository.load_chunks()
    embedding = HashingEmbedding(256)
    store = ChromaVectorStore(
        path="unused",
        collection_name=f"hybrid_{uuid.uuid4().hex}",
        ephemeral=True,
    )
    indexed = index_chunks(records, embedding=embedding, store=store)
    assert indexed == len(records)
    assert store.count() == len(records)

    retriever = RagRetriever(
        records,
        catalog,
        embedding=embedding,
        vector_store=store,
        rrf_k=60,
    )
    assert retriever.vector_size == len(records)

    hits = retriever.search(
        "退款率是多少",
        roles=["finance"],
        data_source_id=source.id,
        top_k=8,
    )
    found = {(hit.source_type, hit.source_id) for hit in hits}
    assert ("glossary", "退款率") in found or ("metric", "refund_rate") in found

    operations_hits = retriever.search(
        "退款率是多少",
        roles=["operations"],
        data_source_id=source.id,
        top_k=8,
    )
    assert not any(
        hit.source_type == "metric" and hit.source_id == "refund_rate" for hit in operations_hits
    )


def test_hybrid_retriever_falls_back_when_vector_store_fails(
    semantic_bundle: SemanticBundle,
    catalog: SemanticCatalog,
) -> None:
    from app.rag.repository import RagChunkRecord

    record = RagChunkRecord(
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        source_type="metric",
        source_id="gmv",
        title="GMV",
        section="指标",
        text="GMV 成交总额 SUM(pay_amount)",
        access_roles=("finance",),
        data_source_id=None,
        version="v1",
    )

    class BrokenStore:
        def count(self) -> int:
            return 1

        def query(self, *args, **kwargs):  # noqa: ANN002, ANN003, ANN201
            raise RuntimeError("chroma down")

    retriever = RagRetriever(
        [record],
        catalog,
        embedding=HashingEmbedding(64),
        vector_store=BrokenStore(),
    )
    hits = retriever.search("GMV", roles=["finance"], top_k=3)
    assert hits
    assert hits[0].source_id == "gmv"
