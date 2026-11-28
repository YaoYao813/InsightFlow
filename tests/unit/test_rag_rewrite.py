"""Deterministic query rewrite tests."""

from __future__ import annotations

from app.rag.rewrite import QueryRewriter, normalize_query
from app.semantic.catalog import SemanticCatalog


def test_normalize_fullwidth_and_punctuation() -> None:
    assert normalize_query("　ＧＭＶ，是多少？ ") == "gmv 是多少"


def test_synonym_expands_to_canonical_term(catalog: SemanticCatalog) -> None:
    result = QueryRewriter(catalog).rewrite("2025 年销售额是多少？")
    assert "GMV" in result.matched_terms
    assert "GMV" in result.expanded


def test_metric_display_name_is_matched(catalog: SemanticCatalog) -> None:
    result = QueryRewriter(catalog).rewrite("客单价是多少？")
    assert "aov" in result.matched_terms


def test_fuzzy_ascii_identifier_is_corrected(catalog: SemanticCatalog) -> None:
    result = QueryRewriter(catalog).rewrite("order_cout 趋势")
    assert "order_count" in result.matched_terms
