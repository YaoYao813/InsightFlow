"""Structure-aware chunking tests."""

from __future__ import annotations

from app.core.config import PROJECT_ROOT
from app.rag.chunking import (
    build_semantic_documents,
    chunk_markdown,
)
from app.rag.ingest import build_doc_documents, build_query_example_documents
from app.semantic.models import SemanticBundle


def test_semantic_documents_cover_metrics_glossary_and_tables(
    semantic_bundle: SemanticBundle,
) -> None:
    documents = build_semantic_documents(semantic_bundle)
    types = {document.source_type for document in documents}
    assert types == {"metric", "glossary", "schema"}
    assert len(documents) == (
        len(semantic_bundle.metrics)
        + len(semantic_bundle.glossary)
        + len(semantic_bundle.warehouse.tables)
    )
    gmv = next(document for document in documents if document.source_id == "gmv")
    assert "SUM(fact_order.pay_amount)" in gmv.chunks[0].text
    assert "finance" in gmv.access_roles


def test_markdown_chunker_preserves_tables_and_code() -> None:
    prose = "退款率口径说明。" * 80
    text = (
        "# 指标文档\n\n"
        "## 退款率\n\n"
        f"{prose}\n\n"
        "| 列 | 说明 |\n|---|---|\n| refund_rate | 退款率 |\n"
        "| refund_amount | 退款金额 |\n\n"
        "```sql\nSELECT SUM(refund_amount) AS refund_amount FROM fact_refund;\n```\n"
    )
    chunks = chunk_markdown(text, title="指标", max_chars=180, overlap=40)
    assert len(chunks) >= 2
    assert all("指标 / 指标文档 / 退款率" in chunk.text for chunk in chunks)
    table_chunks = [chunk for chunk in chunks if "refund_amount | 退款金额" in chunk.text]
    assert table_chunks
    assert any("```sql" in chunk.text and "FROM fact_refund" in chunk.text for chunk in chunks)


def test_chunker_splits_long_prose_with_overlap() -> None:
    paragraph = "这是一个很长的经营分析段落。" * 40
    chunks = chunk_markdown(f"# T\n\n{paragraph}", title="T", max_chars=120, overlap=20)
    assert len(chunks) > 1
    assert chunks[0].text != chunks[1].text


def test_query_examples_are_chunked_as_pairs() -> None:
    documents = build_query_example_documents()
    assert len(documents) == 6
    for document in documents:
        assert document.source_type == "query_example"
        assert len(document.chunks) == 1
        assert "历史问题：" in document.chunks[0].text
        assert "SQL：" in document.chunks[0].text


def test_docs_are_chunked_with_titles() -> None:
    documents = build_doc_documents(PROJECT_ROOT)
    assert documents
    by_id = {document.source_id: document for document in documents}
    assert "PROJECT.md" in by_id
    assert by_id["PROJECT.md"].access_roles
    assert all(document.chunks for document in documents)
