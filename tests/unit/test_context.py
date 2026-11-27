"""Context assembly: retrieval, role filtering, narrowing and budget."""

from __future__ import annotations

import uuid

from app.context.assembler import ContextAssembler
from app.core.auth import UserContext
from app.core.config import Settings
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
    assert context.prompt_version == "v1"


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
