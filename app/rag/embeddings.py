"""Embedding clients: fastembed for Chinese, deterministic hashing for tests."""

from __future__ import annotations

import hashlib
import math
import os
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from app.core.config import Settings
from app.rag.bm25 import tokenize


class EmbeddingClient(Protocol):
    name: str
    dimension: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class HashingEmbedding:
    """Deterministic bag-of-tokens embedding; no model download required."""

    name = "hashing"

    def __init__(self, dimension: int = 256) -> None:
        self.dimension = dimension

    def _embed(self, text: str) -> list[float]:
        vector = [0.0] * self.dimension
        for token in tokenize(text):
            digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
            index = int.from_bytes(digest[:4], "big") % self.dimension
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            vector[index] += sign
        norm = math.sqrt(sum(value * value for value in vector))
        if norm:
            vector = [value / norm for value in vector]
        return vector

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed(text)


class FastEmbedEmbedding:
    """Local ONNX embeddings via fastembed (Chinese model by default)."""

    name = "fastembed"

    def __init__(self, model_name: str, cache_dir: Path | str) -> None:
        from fastembed import TextEmbedding

        cache_path = Path(cache_dir)
        repo = model_name
        for info in TextEmbedding.list_supported_models():
            if info.get("model") == model_name:
                repo = (info.get("sources") or {}).get("hf") or model_name
                break
        # If this model's ONNX weights are cached, avoid a network round-trip
        # (important on machines where HuggingFace is unreachable).
        model_cache = cache_path / f"models--{repo.replace('/', '--')}"
        if any(model_cache.glob("snapshots/*/model*.onnx")):
            os.environ.setdefault("HF_HUB_OFFLINE", "1")

        self.model_name = model_name
        self._model = TextEmbedding(
            model_name=model_name,
            cache_dir=str(cache_path),
        )
        self._dimension: int | None = None

    def _record_dimension(self, vector: list[float]) -> list[float]:
        if self._dimension is None:
            self._dimension = len(vector)
        return vector

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors = [self._record_dimension(vector.tolist()) for vector in self._model.embed(texts)]
        return vectors

    def embed_query(self, text: str) -> list[float]:
        try:
            vector = next(self._model.query_embed(text)).tolist()
        except (AttributeError, TypeError, StopIteration):
            vector = next(self._model.embed([text])).tolist()
        return self._record_dimension(vector)

    @property
    def dimension(self) -> int:
        if self._dimension is None:
            self.embed_query("dimension")
        return int(self._dimension or 0)


@lru_cache(maxsize=4)
def _build_embedding_cached(
    backend: str,
    model_name: str,
    cache_dir: str,
) -> EmbeddingClient:
    if backend == "hashing":
        return HashingEmbedding()
    if backend == "fastembed":
        return FastEmbedEmbedding(model_name=model_name, cache_dir=cache_dir)
    raise ValueError(f"unsupported embedding backend {backend!r}")


def build_embedding_client(settings: Settings) -> EmbeddingClient | None:
    if settings.embedding_backend == "none":
        return None
    return _build_embedding_cached(
        settings.embedding_backend,
        settings.embedding_model,
        str(settings.embedding_cache_path),
    )
