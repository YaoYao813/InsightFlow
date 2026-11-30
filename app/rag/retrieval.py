"""Hybrid BM25 + vector retrieval with ACL filtering and RRF fusion."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.logging import get_logger
from app.rag.bm25 import BM25Index
from app.rag.embeddings import EmbeddingClient, build_embedding_client
from app.rag.repository import RagChunkRecord, RagRepository
from app.rag.rewrite import QueryRewriter, RewriteResult
from app.rag.vector_store import VectorStore, build_vector_store
from app.semantic.catalog import SemanticCatalog

logger = get_logger(__name__)

SourceType = Literal["metric", "glossary", "schema", "doc", "query_example"]
_SOURCE_BOOST = {
    "metric": 0.02,
    "schema": 0.018,
    "query_example": 0.03,
    "glossary": 0.012,
    "doc": 0.0,
}


@dataclass(frozen=True)
class RagHit:
    chunk_id: str
    document_id: str
    source_type: SourceType
    source_id: str
    title: str
    section: str
    text: str
    score: float
    matched_terms: tuple[str, ...] = ()


class RagRetriever:
    def __init__(
        self,
        records: list[RagChunkRecord],
        catalog: SemanticCatalog,
        *,
        embedding: EmbeddingClient | None = None,
        vector_store: VectorStore | None = None,
        rrf_k: int = 60,
    ) -> None:
        self.records = {str(record.chunk_id): record for record in records}
        self.rewriter = QueryRewriter(catalog)
        self.embedding = embedding
        self.vector_store = vector_store
        self.rrf_k = rrf_k
        self.index = BM25Index(
            {
                str(record.chunk_id): (f"{record.title} {record.section} {record.text}")
                for record in records
            }
        )

    @property
    def size(self) -> int:
        return len(self.records)

    @property
    def vector_size(self) -> int:
        if self.vector_store is None:
            return 0
        try:
            return self.vector_store.count()
        except Exception:  # noqa: BLE001 - diagnostics must not break chat
            return 0

    def _allowed(self, record: RagChunkRecord, roles: list[str], data_source_id) -> bool:
        if "admin" not in roles and record.access_roles:
            if not set(roles).intersection(record.access_roles):
                return False
        if data_source_id is not None and record.data_source_id is not None:
            if record.data_source_id != data_source_id:
                return False
        return True

    def rewrite(self, question: str) -> RewriteResult:
        return self.rewriter.rewrite(question)

    def _hit(self, record: RagChunkRecord, score: float, terms: tuple[str, ...]) -> RagHit:
        return RagHit(
            chunk_id=str(record.chunk_id),
            document_id=str(record.document_id),
            source_type=record.source_type,  # type: ignore[arg-type]
            source_id=record.source_id,
            title=record.title,
            section=record.section,
            text=record.text,
            score=round(score, 6),
            matched_terms=terms,
        )

    def _bm25(self, rewritten: RewriteResult, *, limit: int) -> list[tuple[RagChunkRecord, float]]:
        ranked = self.index.search(rewritten.expanded, top_k=limit)
        results: list[tuple[RagChunkRecord, float]] = []
        for chunk_id, score in ranked:
            record = self.records.get(chunk_id)
            if record is not None:
                results.append((record, score))
        return results

    def search(
        self,
        question: str,
        *,
        roles: list[str],
        data_source_id=None,
        top_k: int = 8,
        source_types: set[str] | None = None,
    ) -> list[RagHit]:
        if not self.records:
            return []
        rewritten = self.rewriter.rewrite(question)
        limit = max(top_k * 5, 20)
        bm25_candidates = [
            (record, score)
            for record, score in self._bm25(rewritten, limit=limit)
            if (not source_types or record.source_type in source_types)
            and self._allowed(record, roles, data_source_id)
        ]

        if self.embedding is None or self.vector_store is None:
            return [
                self._hit(record, score, rewritten.matched_terms)
                for record, score in bm25_candidates[:top_k]
            ]

        try:
            vector_raw = self.vector_store.query(
                self.embedding.embed_query(rewritten.expanded),
                roles=roles,
                data_source_id=data_source_id,
                top_k=limit,
            )
        except Exception:  # noqa: BLE001 - degrade to BM25, never break chat
            logger.warning("vector retrieval failed; falling back to BM25", exc_info=True)
            return [
                self._hit(record, score, rewritten.matched_terms)
                for record, score in bm25_candidates[:top_k]
            ]

        vector_candidates: list[tuple[RagChunkRecord, float]] = []
        for hit in vector_raw:
            record = self.records.get(hit.id)
            if record is None:
                continue
            if source_types and record.source_type not in source_types:
                continue
            if not self._allowed(record, roles, data_source_id):
                continue
            vector_candidates.append((record, hit.score))

        fused: dict[str, float] = defaultdict(float)
        by_id: dict[str, RagChunkRecord] = {}
        for rank, (record, _score) in enumerate(bm25_candidates):
            chunk_id = str(record.chunk_id)
            fused[chunk_id] += 1.0 / (self.rrf_k + rank + 1)
            by_id[chunk_id] = record
        for rank, (record, _score) in enumerate(vector_candidates):
            chunk_id = str(record.chunk_id)
            fused[chunk_id] += 1.0 / (self.rrf_k + rank + 1)
            by_id[chunk_id] = record

        def _boost(record: RagChunkRecord) -> float:
            boost = _SOURCE_BOOST.get(record.source_type, 0.0)
            for term in rewritten.matched_terms:
                lowered = term.lower()
                if lowered in record.title.lower() or lowered == record.source_id.lower():
                    boost += 0.01
            return boost

        ranked_ids = sorted(
            fused,
            key=lambda chunk_id: (-(fused[chunk_id] + _boost(by_id[chunk_id])), chunk_id),
        )
        return [
            self._hit(
                by_id[chunk_id], fused[chunk_id] + _boost(by_id[chunk_id]), rewritten.matched_terms
            )
            for chunk_id in ranked_ids[:top_k]
        ]


async def load_retriever(
    session: AsyncSession,
    catalog: SemanticCatalog,
    settings: Settings | None = None,
) -> RagRetriever:
    records = await RagRepository(session).load_chunks()
    embedding: EmbeddingClient | None = None
    vector_store: VectorStore | None = None
    rrf_k = 60
    if settings is not None and settings.vector_enabled:
        try:
            embedding = build_embedding_client(settings)
            vector_store = build_vector_store(settings)
            rrf_k = settings.hybrid_rrf_k
        except Exception:  # noqa: BLE001 - vector backends are optional at runtime
            logger.warning("vector backend unavailable; using BM25 only", exc_info=True)
            embedding = None
            vector_store = None
    return RagRetriever(
        records,
        catalog,
        embedding=embedding,
        vector_store=vector_store,
        rrf_k=rrf_k,
    )
