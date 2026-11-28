"""BM25 retrieval with role/data-source filtering and deterministic rewrite."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.rag.bm25 import BM25Index
from app.rag.repository import RagChunkRecord, RagRepository
from app.rag.rewrite import QueryRewriter, RewriteResult
from app.semantic.catalog import SemanticCatalog

SourceType = Literal["metric", "glossary", "schema", "doc", "query_example"]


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
    def __init__(self, records: list[RagChunkRecord], catalog: SemanticCatalog) -> None:
        self.records = {str(record.chunk_id): record for record in records}
        self.rewriter = QueryRewriter(catalog)
        self.index = BM25Index(
            {
                str(record.chunk_id): (f"{record.title} {record.section} {record.text}")
                for record in records
            }
        )

    @property
    def size(self) -> int:
        return len(self.records)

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
        ranked = self.index.search(rewritten.expanded, top_k=max(top_k * 5, 20))
        hits: list[RagHit] = []
        for chunk_id, score in ranked:
            record = self.records.get(chunk_id)
            if record is None:
                continue
            if source_types and record.source_type not in source_types:
                continue
            if not self._allowed(record, roles, data_source_id):
                continue
            hits.append(
                RagHit(
                    chunk_id=chunk_id,
                    document_id=str(record.document_id),
                    source_type=record.source_type,  # type: ignore[arg-type]
                    source_id=record.source_id,
                    title=record.title,
                    section=record.section,
                    text=record.text,
                    score=round(score, 4),
                    matched_terms=rewritten.matched_terms,
                )
            )
            if len(hits) >= top_k:
                break
        return hits


async def load_retriever(
    session: AsyncSession,
    catalog: SemanticCatalog,
) -> RagRetriever:
    records = await RagRepository(session).load_chunks()
    return RagRetriever(records, catalog)
