"""Semantic tools: role filtering, schema lookup and governed validation."""

from __future__ import annotations

from app.semantic.catalog import SemanticCatalog
from app.sql.guard import GuardPolicy
from app.tools.registry import ToolContext
from app.tools.semantic import (
    MetricLookupArgs,
    MetricLookupTool,
    SchemaLookupArgs,
    SchemaLookupTool,
    SemanticSearchArgs,
    SemanticSearchTool,
)
from app.tools.sql_validate import SqlValidateArgs, SqlValidateTool


def _context(role: str, scopes: list[str]) -> ToolContext:
    return ToolContext(
        request_id="req_tool",
        username=role,
        roles=[role],
        scopes=scopes,
    )


async def test_metric_lookup_respects_role(catalog: SemanticCatalog) -> None:
    tool = MetricLookupTool(catalog)
    result = await tool.run(
        MetricLookupArgs(names=["gmv", "refund_rate"]),
        _context("operations", ["chat:ask", "metric:read"]),
    )
    names = {metric.name for metric in result.metrics}
    assert "gmv" in names
    assert "refund_rate" not in names
    gmv = next(metric for metric in result.metrics if metric.name == "gmv")
    assert "pay_amount" in gmv.sql_expression


async def test_metric_lookup_by_query(catalog: SemanticCatalog) -> None:
    tool = MetricLookupTool(catalog)
    result = await tool.run(
        MetricLookupArgs(query="复购率"),
        _context("operations", ["chat:ask", "metric:read"]),
    )
    assert "repurchase_rate" in {metric.name for metric in result.metrics}


async def test_metric_lookup_finds_new_user_aov(catalog: SemanticCatalog) -> None:
    tool = MetricLookupTool(catalog)
    result = await tool.run(
        MetricLookupArgs(query="新客客单价"),
        _context("finance", ["chat:ask", "metric:read"]),
    )
    names = {metric.name for metric in result.metrics}
    assert "new_user_aov" in names


async def test_refund_metric_lookup_includes_province(catalog: SemanticCatalog) -> None:
    tool = MetricLookupTool(catalog)
    result = await tool.run(
        MetricLookupArgs(names=["refund_amount"]),
        _context("finance", ["chat:ask", "metric:read"]),
    )
    refund = next(metric for metric in result.metrics if metric.name == "refund_amount")
    assert {"province", "region"} <= set(refund.dimensions)


async def test_schema_lookup(catalog: SemanticCatalog) -> None:
    tool = SchemaLookupTool(catalog)
    result = await tool.run(
        SchemaLookupArgs(tables=["fact_order", "missing_table"]),
        _context("analyst", ["schema:read"]),
    )
    assert [table.name for table in result.tables] == ["fact_order"]
    assert result.missing_tables == ["missing_table"]
    columns = {column.name for column in result.tables[0].columns}
    assert {"order_id", "pay_amount", "order_date_key"} <= columns


async def test_semantic_search_returns_metrics_and_glossary(
    catalog: SemanticCatalog,
) -> None:
    tool = SemanticSearchTool(catalog)
    result = await tool.run(
        SemanticSearchArgs(query="GMV 渠道", top_k=8),
        _context("finance", ["chat:ask", "metric:read"]),
    )
    source_ids = {(hit.source_type, hit.source_id) for hit in result.hits}
    assert ("metric", "gmv") in source_ids
    assert any(source_type == "glossary" for source_type, _ in source_ids)


async def test_sql_validate_allows_and_rejects(guard_policy: GuardPolicy) -> None:
    tool = SqlValidateTool(guard_policy)
    context = _context("analyst", ["chat:ask"])
    valid = await tool.run(SqlValidateArgs(sql="SELECT pay_amount FROM fact_order"), context)
    assert valid.valid is True
    assert valid.normalized_sql
    assert valid.limit_applied == 1000

    invalid = await tool.run(SqlValidateArgs(sql="DELETE FROM fact_order"), context)
    assert invalid.valid is False
    assert "SELECT/WITH" in (invalid.reason or "")
