"""Persist and load canonical RAG documents/chunks in PostgreSQL."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import RagChunk, RagDocument
from app.rag.chunking import DocumentDraft

KNOWN_SOURCE_TYPES = (
    "metric",
    "glossary",
    "schema",
    "doc",
    "query_example",
)


@dataclass(frozen=True)
class RagChunkRecord:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    source_type: str
    source_id: str
    title: str
    section: str
    text: str
    access_roles: tuple[str, ...]
    data_source_id: uuid.UUID | None
    version: str


@dataclass
class IngestStats:
    created: int = 0
    updated: int = 0
    skipped: int = 0
    deleted_documents: int = 0


class RagRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _find_document(self, draft: DocumentDraft) -> RagDocument | None:
        return (
            await self.session.execute(
                select(RagDocument).where(
                    RagDocument.source_type == draft.source_type,
                    RagDocument.source_id == draft.source_id,
                    RagDocument.version == draft.version,
                )
            )
        ).scalar_one_or_none()

    async def replace_document(
        self,
        draft: DocumentDraft,
        *,
        data_source_id: uuid.UUID | None,
    ) -> str:
        existing = await self._find_document(draft)
        if existing is not None and existing.content_hash == draft.content_hash:
            existing.title = draft.title
            existing.access_roles = list(draft.access_roles)
            existing.data_source_id = data_source_id
            return "skipped"

        if existing is None:
            document = RagDocument(
                source_type=draft.source_type,
                source_id=draft.source_id,
                title=draft.title,
                data_source_id=data_source_id,
                access_roles=list(draft.access_roles),
                version=draft.version,
                content_hash=draft.content_hash,
            )
            self.session.add(document)
            await self.session.flush()
            action = "created"
        else:
            document = existing
            document.title = draft.title
            document.data_source_id = data_source_id
            document.access_roles = list(draft.access_roles)
            document.content_hash = draft.content_hash
            await self.session.execute(delete(RagChunk).where(RagChunk.document_id == document.id))
            action = "updated"

        for ordinal, chunk in enumerate(draft.chunks):
            self.session.add(
                RagChunk(
                    document_id=document.id,
                    ordinal=ordinal,
                    text=chunk.text,
                    token_count=chunk.token_count,
                    chunk_metadata={
                        "section": chunk.section,
                        **chunk.metadata,
                    },
                    content_hash=chunk.content_hash,
                )
            )
        await self.session.flush()
        return action

    async def ingest(
        self,
        drafts: list[DocumentDraft],
        *,
        data_source_id: uuid.UUID | None,
        prune: bool = True,
    ) -> IngestStats:
        stats = IngestStats()
        keys = {(draft.source_type, draft.source_id, draft.version) for draft in drafts}
        for draft in drafts:
            action = await self.replace_document(draft, data_source_id=data_source_id)
            if action == "created":
                stats.created += 1
            elif action == "updated":
                stats.updated += 1
            else:
                stats.skipped += 1

        if prune:
            rows = list(
                (
                    await self.session.execute(
                        select(RagDocument).where(RagDocument.source_type.in_(KNOWN_SOURCE_TYPES))
                    )
                ).scalars()
            )
            for document in rows:
                if (
                    document.source_type,
                    document.source_id,
                    document.version,
                ) not in keys:
                    await self.session.delete(document)
                    stats.deleted_documents += 1
        await self.session.flush()
        return stats

    async def load_chunks(self) -> list[RagChunkRecord]:
        rows = (
            await self.session.execute(
                select(RagChunk, RagDocument)
                .join(RagDocument, RagDocument.id == RagChunk.document_id)
                .order_by(RagDocument.source_type, RagDocument.source_id, RagChunk.ordinal)
            )
        ).all()
        records: list[RagChunkRecord] = []
        for chunk, document in rows:
            metadata = chunk.chunk_metadata or {}
            records.append(
                RagChunkRecord(
                    chunk_id=chunk.id,
                    document_id=document.id,
                    source_type=document.source_type,
                    source_id=document.source_id,
                    title=document.title,
                    section=str(metadata.get("section", "")),
                    text=chunk.text,
                    access_roles=tuple(document.access_roles or []),
                    data_source_id=document.data_source_id,
                    version=document.version,
                )
            )
        return records
