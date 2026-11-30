"""Chroma-backed vector store with role/data-source ACL metadata."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

from app.core.config import Settings
from app.rag.repository import RagChunkRecord
from app.semantic.models import BUILTIN_ROLES


@dataclass(frozen=True)
class VectorRecord:
    id: str
    text: str
    embedding: list[float]
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class VectorHit:
    id: str
    score: float
    metadata: dict[str, Any] = field(default_factory=dict)


class VectorStore(Protocol):
    def upsert(self, records: list[VectorRecord]) -> None: ...

    def query(
        self,
        embedding: list[float],
        *,
        roles: list[str],
        data_source_id: Any = None,
        top_k: int = 20,
    ) -> list[VectorHit]: ...

    def ids(self) -> list[str]: ...

    def delete(self, ids: list[str]) -> None: ...

    def count(self) -> int: ...


def build_chunk_metadata(record: RagChunkRecord) -> dict[str, Any]:
    roles = set(record.access_roles)
    metadata: dict[str, Any] = {
        "source_type": record.source_type,
        "source_id": record.source_id,
        "title": record.title[:200],
        "section": record.section[:200],
        "document_id": str(record.document_id),
        "version": record.version,
        "data_source_id": str(record.data_source_id) if record.data_source_id else "",
        "public": not roles,
    }
    for role in BUILTIN_ROLES:
        metadata[f"role_{role}"] = role in roles
    return metadata


class ChromaVectorStore:
    def __init__(
        self,
        path: Path | str,
        *,
        collection_name: str = "semantic_docs",
        ephemeral: bool = False,
    ) -> None:
        os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")
        import chromadb

        self.path = Path(path)
        if ephemeral:
            self._client = chromadb.EphemeralClient()
        else:
            self.path.mkdir(parents=True, exist_ok=True)
            self._client = chromadb.PersistentClient(path=str(self.path))
        self.collection_name = collection_name
        self._collection = self._client.get_or_create_collection(
            name=collection_name,
            metadata={"hnsw:space": "cosine"},
        )

    def upsert(self, records: list[VectorRecord]) -> None:
        if not records:
            return
        self._collection.upsert(
            ids=[record.id for record in records],
            documents=[record.text for record in records],
            embeddings=[record.embedding for record in records],
            metadatas=[record.metadata for record in records],
        )

    def _where(self, roles: list[str], data_source_id: Any) -> dict[str, Any] | None:
        conditions: list[dict[str, Any]] = []
        if data_source_id is not None:
            conditions.append({"data_source_id": str(data_source_id)})
        if "admin" not in roles:
            role_conditions: list[dict[str, Any]] = [{"public": True}]
            role_conditions.extend(
                {f"role_{role}": True} for role in roles if role in BUILTIN_ROLES
            )
            if len(role_conditions) == 1:
                conditions.append(role_conditions[0])
            else:
                conditions.append({"$or": role_conditions})
        if not conditions:
            return None
        return conditions[0] if len(conditions) == 1 else {"$and": conditions}

    def query(
        self,
        embedding: list[float],
        *,
        roles: list[str],
        data_source_id: Any = None,
        top_k: int = 20,
    ) -> list[VectorHit]:
        if self.count() == 0:
            return []
        where = self._where(roles, data_source_id)
        result = self._collection.query(
            query_embeddings=[embedding],
            n_results=top_k,
            where=where,
            include=["metadatas", "distances", "documents"],
        )
        ids = (result.get("ids") or [[]])[0]
        distances = (result.get("distances") or [[]])[0]
        metadatas = (result.get("metadatas") or [[]])[0]
        hits: list[VectorHit] = []
        for index, chunk_id in enumerate(ids):
            distance = float(distances[index]) if index < len(distances) else 1.0
            metadata = metadatas[index] if index < len(metadatas) else {}
            hits.append(
                VectorHit(
                    id=str(chunk_id),
                    score=round(1.0 - distance, 6),
                    metadata=metadata or {},
                )
            )
        return hits

    def ids(self) -> list[str]:
        result = self._collection.get()
        return [str(item) for item in (result.get("ids") or [])]

    def delete(self, ids: list[str]) -> None:
        if ids:
            self._collection.delete(ids=ids)

    def count(self) -> int:
        return int(self._collection.count())

    def reset(self) -> None:
        self._client.delete_collection(self.collection_name)
        self._collection = self._client.create_collection(
            name=self.collection_name,
            metadata={"hnsw:space": "cosine"},
        )


@lru_cache(maxsize=4)
def _build_vector_store_cached(path: str, collection_name: str) -> VectorStore:
    return ChromaVectorStore(path=path, collection_name=collection_name)


def build_vector_store(settings: Settings) -> VectorStore | None:
    if settings.vector_backend == "none":
        return None
    if settings.vector_backend == "chroma":
        return _build_vector_store_cached(str(settings.chroma_path), settings.chroma_collection)
    raise ValueError(f"unsupported vector backend {settings.vector_backend!r}")
