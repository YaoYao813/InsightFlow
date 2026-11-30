"""Sync canonical RAG chunks into the vector store."""

from __future__ import annotations

from app.rag.embeddings import EmbeddingClient
from app.rag.repository import RagChunkRecord
from app.rag.vector_store import VectorRecord, VectorStore, build_chunk_metadata


def index_chunks(
    records: list[RagChunkRecord],
    *,
    embedding: EmbeddingClient,
    store: VectorStore,
    batch_size: int = 64,
) -> int:
    """Embed all chunks and upsert; remove vectors no longer in PostgreSQL."""
    current_ids = {str(record.chunk_id) for record in records}
    if records:
        for start in range(0, len(records), batch_size):
            batch = records[start : start + batch_size]
            vectors = embedding.embed_documents([record.text for record in batch])
            store.upsert(
                [
                    VectorRecord(
                        id=str(record.chunk_id),
                        text=record.text,
                        embedding=vector,
                        metadata=build_chunk_metadata(record),
                    )
                    for record, vector in zip(batch, vectors, strict=True)
                ]
            )
    stale = sorted(set(store.ids()) - current_ids)
    if stale:
        store.delete(stale)
    return len(records)
