"""Deterministic hashing embedding tests."""

from __future__ import annotations

import math

from app.rag.embeddings import HashingEmbedding


def test_hashing_embedding_is_deterministic_and_normalized() -> None:
    embedding = HashingEmbedding(dimension=128)
    first = embedding.embed_query("2025 年各渠道 GMV")
    second = embedding.embed_query("2025 年各渠道 GMV")
    assert first == second
    assert len(first) == 128
    norm = math.sqrt(sum(value * value for value in first))
    assert abs(norm - 1.0) < 0.001


def test_hashing_documents_and_query_share_space() -> None:
    embedding = HashingEmbedding(dimension=64)
    docs = embedding.embed_documents(["GMV 成交总额", "退款率"])
    query = embedding.embed_query("GMV")
    assert len(docs) == 2
    assert len(query) == 64
    assert docs[0] != docs[1]


def test_empty_text_returns_zero_vector() -> None:
    assert all(value == 0 for value in HashingEmbedding(16).embed_query(""))
