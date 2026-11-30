"""Chroma vector store ACL and lifecycle tests."""

from __future__ import annotations

import uuid

import pytest

pytest.importorskip("chromadb")

from app.rag.embeddings import HashingEmbedding  # noqa: E402
from app.rag.repository import RagChunkRecord  # noqa: E402
from app.rag.vector_store import (  # noqa: E402
    ChromaVectorStore,
    VectorRecord,
    build_chunk_metadata,
)


def _record(
    *,
    text: str,
    roles: tuple[str, ...],
    source_type: str = "metric",
    source_id: str = "gmv",
    data_source_id: uuid.UUID | None = None,
) -> RagChunkRecord:
    return RagChunkRecord(
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        source_type=source_type,
        source_id=source_id,
        title=source_id,
        section="指标",
        text=text,
        access_roles=roles,
        data_source_id=data_source_id,
        version="v1",
    )


def test_chroma_acl_filters_roles_and_sources() -> None:
    source_a = uuid.uuid4()
    source_b = uuid.uuid4()
    embedding = HashingEmbedding(128)
    store = ChromaVectorStore(
        path="unused",
        collection_name=f"test_{uuid.uuid4().hex}",
        ephemeral=True,
    )
    finance = _record(
        text="GMV 成交总额 pay_amount",
        roles=("finance",),
        data_source_id=source_a,
    )
    operations = _record(
        text="秒杀活动 GMV seckill",
        roles=("operations",),
        source_type="metric",
        source_id="seckill_gmv",
        data_source_id=source_a,
    )
    public = _record(
        text="业务文档 GMV 口径说明",
        roles=(),
        source_type="doc",
        source_id="PROJECT.md",
        data_source_id=source_a,
    )
    other_source = _record(
        text="另一个数据源 GMV",
        roles=("finance",),
        data_source_id=source_b,
    )
    records = [finance, operations, public, other_source]
    store.upsert(
        [
            VectorRecord(
                id=str(record.chunk_id),
                text=record.text,
                embedding=embedding.embed_query(record.text),
                metadata=build_chunk_metadata(record),
            )
            for record in records
        ]
    )
    assert store.count() == 4

    query = embedding.embed_query("GMV")
    ops_hits = store.query(query, roles=["operations"], data_source_id=source_a, top_k=10)
    ops_ids = {hit.id for hit in ops_hits}
    assert str(operations.chunk_id) in ops_ids
    assert str(public.chunk_id) in ops_ids
    assert str(finance.chunk_id) not in ops_ids
    assert str(other_source.chunk_id) not in ops_ids

    finance_hits = store.query(query, roles=["finance"], data_source_id=source_a, top_k=10)
    assert {hit.id for hit in finance_hits} == {
        str(finance.chunk_id),
        str(public.chunk_id),
    }

    admin_hits = store.query(query, roles=["admin"], data_source_id=source_a, top_k=10)
    assert len(admin_hits) == 3

    store.delete([str(public.chunk_id)])
    assert store.count() == 3
    store.reset()
    assert store.count() == 0
