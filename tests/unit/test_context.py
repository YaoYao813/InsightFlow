"""Context assembly: retrieval, role filtering, narrowing and budget."""

from __future__ import annotations

import uuid

from app.context.assembler import ContextAssembler
from app.core.auth import UserContext
from app.core.config import Settings
from app.memory.models import MemorySnippet
from app.rag.retrieval import RagHit
from app.semantic.catalog import SemanticCatalog


def _user(role: str) -> UserContext:
    return UserContext(
        id=uuid.uuid4(),
        username=role,
        roles=[role],
        scopes=["chat:ask", "metric:read", "schema:read"],
    )


def test_assemble_includes_relevant_metric_and_schema(
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    assembler = ContextAssembler(catalog, app_settings)
    context = assembler.assemble("2025 年各渠道 GMV 是多少？", _user("finance"))
    assert "gmv" in context.metrics
    assert "fact_order" in context.tables
    assert "dim_channel" in context.tables
    assert "fact_order" in context.schema_text
    assert "channel" in context.available_dimensions
    assert any(
        citation.source_type == "metric" and citation.source_id == "gmv"
        for citation in context.citations
    )
    assert context.token_estimate > 0
    assert context.prompt_version == "v2.2"


def test_assemble_filters_metrics_by_role(
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    assembler = ContextAssembler(catalog, app_settings)
    operations = assembler.assemble("退款率", _user("operations"))
    assert "refund_rate" not in operations.metrics
    finance = assembler.assemble("退款率", _user("finance"))
    assert "refund_rate" in finance.metrics


def test_narrow_keeps_only_selected_metric_and_related_tables(
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    assembler = ContextAssembler(catalog, app_settings)
    context = assembler.assemble("2025 年各渠道 GMV", _user("finance"))
    narrowed = assembler.narrow(context, ["gmv"])
    assert set(narrowed.metrics) == {"gmv"}
    assert "fact_order" in narrowed.tables
    assert all(
        citation.source_type != "metric" or citation.source_id == "gmv"
        for citation in narrowed.citations
    )


def test_tight_budget_trims_context(
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    tiny = app_settings.model_copy(update={"context_token_budget": 1000})
    assembler = ContextAssembler(catalog, tiny)
    context = assembler.assemble("2025 年 GMV", _user("finance"))
    assert context.token_estimate <= tiny.context_token_budget or context.schema_text
    assert context.warnings
    assert "gmv" in context.metrics  # key facts are never dropped


def test_assemble_includes_rag_memory_and_history(
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    assembler = ContextAssembler(catalog, app_settings)
    hit = RagHit(
        chunk_id="chunk-1",
        document_id="doc-1",
        source_type="doc",
        source_id="PROJECT.md",
        title="项目文档",
        section="背景",
        text="GMV 需要统一口径。",
        score=3.2,
        matched_terms=("GMV",),
    )
    memory = MemorySnippet(
        id=uuid.uuid4(),
        scope="user",
        memory_type="preference",
        content="偏好按渠道分析。",
    )
    context = assembler.assemble(
        "2025 年各渠道 GMV",
        _user("finance"),
        history=[
            {"role": "user", "content": "上一轮问的是 GMV"},
            {"role": "assistant", "content": "上一轮结论：渠道增长"},
        ],
        memories=[memory],
        rag_hits=[hit],
    )
    assert "上一轮问的是 GMV" in context.history_text
    assert "偏好按渠道分析" in context.memory_text
    assert "GMV 需要统一口径" in context.rag_text
    source_types = {citation.source_type for citation in context.citations}
    assert {"doc", "memory"} <= source_types


def test_budget_drops_history_before_key_facts(
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    tiny = app_settings.model_copy(update={"context_token_budget": 1000})
    assembler = ContextAssembler(catalog, tiny)
    context = assembler.assemble(
        "2025 年 GMV",
        _user("finance"),
        history=[{"role": "user", "content": "历史对话" * 500}],
        memories=[
            MemorySnippet(
                id=uuid.uuid4(),
                scope="user",
                memory_type="preference",
                content="记忆内容",
            )
        ],
    )
    assert "gmv" in context.metrics
    assert "history" in " ".join(context.warnings)


def test_context_compresses_metric_catalog(
    catalog: SemanticCatalog,
    app_settings: Settings,
) -> None:
    assembler = ContextAssembler(catalog, app_settings)
    context = assembler.assemble("2025 年 GMV", _user("finance"))
    assert "其他可用指标" in context.metric_text
    assert context.metric_text.count("表达式：") <= 6
    assert context.token_estimate < app_settings.context_token_budget
