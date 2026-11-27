"""Deterministic context assembly: metrics, schema, glossary and citations.

Phase 2 uses keyword retrieval over the semantic layer; vectors arrive in Phase 4.
"""

from __future__ import annotations

from collections.abc import Iterable

from app.context.models import AssembledContext, ContextEvidence
from app.context.prompts import PROMPT_VERSION, render_metrics
from app.core.auth import UserContext
from app.core.config import Settings
from app.semantic.catalog import SemanticCatalog
from app.semantic.models import GlossaryTermSpec, MetricSpec, TableSpec


def estimate_tokens(text: str) -> int:
    """Conservative character-based estimate (Chinese ≈ 1 token/char)."""
    return max(1, len(text) // 2)


def _render_schema(tables: dict[str, TableSpec]) -> str:
    lines: list[str] = []
    for name, table in tables.items():
        lines.append(f"表 {name}（{table.description or '无描述'}）")
        columns = ", ".join(
            f"{column_name} {column.data_type}" for column_name, column in table.columns.items()
        )
        lines.append(f"  列：{columns}")
    return "\n".join(lines)


def _render_joins(catalog: SemanticCatalog, tables: list[str]) -> str:
    table_set = set(tables)
    lines = [
        f"- {join.left_table} <-> {join.right_table}: {join.condition}"
        f" [{join.join_type}, {join.cardinality or 'N:1'}]"
        for join in catalog.bundle.joins
        if join.left_table in table_set and join.right_table in table_set
    ]
    return "\n".join(lines) if lines else "（无）"


def _render_glossary(terms: Iterable[GlossaryTermSpec]) -> str:
    return (
        "\n".join(
            f"- {term.term}（同义词：{', '.join(term.synonyms) or '无'}）：{term.definition}"
            for term in terms
        )
        or "（无匹配术语）"
    )


class ContextAssembler:
    """Builds the minimal, role-filtered context for one question."""

    def __init__(self, catalog: SemanticCatalog, settings: Settings) -> None:
        self.catalog = catalog
        self.settings = settings

    def assemble(self, question: str, user: UserContext) -> AssembledContext:
        accessible: dict[str, MetricSpec] = self.catalog.accessible_metrics(user.roles)
        selected = self.catalog.search_metrics(question, user.roles, top_k=6)

        # Generation may need neighbouring facts (e.g. item -> order -> channel),
        # so expose tables for all accessible metrics, not only the top matches.
        tables = self.catalog.related_tables(list(accessible)) or sorted(
            self.catalog.bundle.warehouse.tables
        )
        schema = self.catalog.schema(list(accessible))
        glossary = self.catalog.search_glossary(question)
        dimensions = sorted({dim for spec in accessible.values() for dim in spec.dimensions})

        citations: list[ContextEvidence] = []
        for name, spec, score in selected:
            citations.append(
                ContextEvidence(
                    source_type="metric",
                    source_id=name,
                    title=spec.display_name,
                    snippet=f"{spec.description} 表达式：{spec.sql_expression}",
                    score=score,
                )
            )
        for term in glossary:
            citations.append(
                ContextEvidence(
                    source_type="glossary",
                    source_id=term.term,
                    title=term.term,
                    snippet=term.definition,
                    score=1,
                )
            )

        metric_text = render_metrics(accessible)
        schema_text = _render_schema(schema)
        joins_text = _render_joins(self.catalog, tables)
        glossary_text = _render_glossary(glossary)
        budget = self.settings.context_token_budget
        token_estimate = estimate_tokens(
            question + metric_text + schema_text + joins_text + glossary_text
        )
        warnings: list[str] = []
        if token_estimate > budget:
            glossary_text = ""
            warnings.append("glossary dropped to fit context budget")
            token_estimate = estimate_tokens(question + metric_text + schema_text + joins_text)
        if token_estimate > budget:
            allowed_chars = max(
                1000, budget * 2 - len(question) - len(metric_text) - len(joins_text)
            )
            schema_text = schema_text[:allowed_chars]
            warnings.append("schema truncated to fit context budget")
            token_estimate = estimate_tokens(question + metric_text + schema_text + joins_text)

        return AssembledContext(
            question=question,
            roles=user.roles,
            metrics=accessible,
            tables=tables,
            available_dimensions=dimensions,
            metric_text=metric_text,
            schema_text=schema_text,
            joins_text=joins_text,
            glossary_text=glossary_text,
            citations=citations,
            token_estimate=token_estimate,
            prompt_version=PROMPT_VERSION,
            warnings=warnings,
        )

    def narrow(self, context: AssembledContext, metric_names: list[str]) -> AssembledContext:
        """Restrict metrics/schema/citations to those chosen by intent parsing."""
        chosen = {name: spec for name, spec in context.metrics.items() if name in set(metric_names)}
        if not chosen:
            chosen = context.metrics
        tables = self.catalog.related_tables(list(chosen))
        schema = self.catalog.schema(list(chosen))
        citations = [
            citation
            for citation in context.citations
            if citation.source_type != "metric" or citation.source_id in chosen
        ]
        for name, spec in chosen.items():
            if not any(
                citation.source_type == "metric" and citation.source_id == name
                for citation in citations
            ):
                citations.append(
                    ContextEvidence(
                        source_type="metric",
                        source_id=name,
                        title=spec.display_name,
                        snippet=f"{spec.description} 表达式：{spec.sql_expression}",
                    )
                )
        metric_text = render_metrics(chosen)
        schema_text = _render_schema(schema)
        joins_text = _render_joins(self.catalog, tables)
        return context.model_copy(
            update={
                "metrics": chosen,
                "tables": tables,
                "metric_text": metric_text,
                "schema_text": schema_text,
                "joins_text": joins_text,
                "citations": citations,
                "token_estimate": estimate_tokens(
                    context.question + metric_text + schema_text + joins_text
                ),
            }
        )
