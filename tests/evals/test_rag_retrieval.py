"""RAG Recall@5 on representative business questions."""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import PROJECT_ROOT
from app.db.models import DataSource
from app.rag.ingest import build_all_documents
from app.rag.repository import RagRepository
from app.rag.retrieval import load_retriever
from app.semantic.catalog import SemanticCatalog
from app.semantic.models import SemanticBundle

SEMANTIC_DIR = PROJECT_ROOT / "app" / "semantic"

RAG_CASES = [
    ("GMV 的口径是什么", {("metric", "gmv"), ("glossary", "GMV")}),
    ("客单价怎么算", {("metric", "aov"), ("glossary", "客单价")}),
    ("退款率如何统计", {("metric", "refund_rate"), ("glossary", "退款率")}),
    ("复购率定义", {("metric", "repurchase_rate"), ("glossary", "复购率")}),
    ("可售库存口径", {("metric", "available_stock"), ("schema", "fact_inventory_snapshot")}),
    ("秒杀 GMV 怎么算", {("metric", "seckill_gmv"), ("metric", "gmv")}),
    ("fact_order 有哪些字段", {("schema", "fact_order")}),
    ("退款表结构", {("schema", "fact_refund")}),
    ("渠道维度", {("schema", "dim_channel"), ("metric", "gmv")}),
    ("用户等级分析", {("schema", "dim_user"), ("metric", "aov")}),
    ("订单明细 join", {("schema", "fact_order_item"), ("schema", "fact_order")}),
    ("历史 SQL 半年订单数", {("query_example", "qsql-002")}),
]


@pytest.mark.slow
async def test_rag_recall_at_5(
    seeded_session: AsyncSession,
    semantic_bundle: SemanticBundle,
    catalog: SemanticCatalog,
) -> None:
    source = (
        await seeded_session.execute(select(DataSource).where(DataSource.name == "local_duckdb"))
    ).scalar_one()
    documents = build_all_documents(
        semantic_dir=SEMANTIC_DIR,
        docs_root=PROJECT_ROOT,
        include_docs=False,
    )
    await RagRepository(seeded_session).ingest(documents, data_source_id=source.id)
    await seeded_session.commit()
    retriever = await load_retriever(seeded_session, catalog)

    hits = 0
    for question, expected in RAG_CASES:
        results = retriever.search(
            question,
            roles=["finance"],
            data_source_id=source.id,
            top_k=5,
        )
        found = {(hit.source_type, hit.source_id) for hit in results}
        if found & expected:
            hits += 1
    recall = hits / len(RAG_CASES)
    assert recall >= 0.9, f"Recall@5={recall:.2f}; hits={hits}/{len(RAG_CASES)}"
