"""BM25 tokenization and ranking."""

from __future__ import annotations

from app.rag.bm25 import BM25Index, tokenize


def test_cjk_bigram_and_ascii_tokens() -> None:
    tokens = tokenize("GMV 退款率和 fact_order.pay_amount")
    assert "gmv" in tokens
    assert "退款" in tokens
    assert "款率" in tokens
    assert "fact_order" in tokens
    assert "pay_amount" in tokens


def test_bm25_ranks_exact_business_terms() -> None:
    index = BM25Index(
        {
            "gmv": "指标 GMV 成交总额 SUM(pay_amount)",
            "refund": "指标 退款率 refund_amount / gmv",
            "stock": "可售库存 available_stock",
        }
    )
    hits = index.search("退款率是多少", top_k=2)
    assert hits
    assert hits[0][0] == "refund"
    assert index.search("完全不存在的问题") == []
