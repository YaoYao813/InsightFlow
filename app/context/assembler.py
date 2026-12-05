"""Deterministic, budget-aware context assembly for the single agent."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from app.context.models import AssembledContext, ContextEvidence
from app.context.prompts import PROMPT_VERSION, render_metrics
from app.core.auth import UserContext
from app.core.config import Settings
from app.memory.models import MemorySnippet
from app.rag.retrieval import RagHit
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


def _render_history(history: Sequence[dict[str, Any]] | None) -> str:
    if not history:
        return ""
    lines = []
    for message in history[-4:]:
        content = str(message.get("content", "")).replace("\n", " ")[:200]
        lines.append(f"- {message.get('role', 'user')}: {content}")
    return "\n".join(lines)


def _render_memories(memories: Sequence[MemorySnippet] | None) -> str:
    if not memories:
        return ""
    return "\n".join(
        f"- [{memory.scope}/{memory.memory_type}] {memory.content[:200]}" for memory in memories[:4]
    )


def _render_rag(hits: Sequence[RagHit] | None, *, limit: int = 3) -> str:
    if not hits:
        return ""
    lines = []
    for hit in hits[:limit]:
        snippet = hit.text.replace("\n", " ")[:250]
        section = f" / {hit.section}" if hit.section else ""
        lines.append(f"- [{hit.source_type}] {hit.title}{section}: {snippet}")
    return "\n".join(lines)


def _render_compact_metrics(metrics: dict[str, MetricSpec]) -> str:
    if not metrics:
        return ""
    return "\n".join(
        f"- {name}（{spec.display_name}）：维度 {', '.join(spec.dimensions) or '无'}"
        for name, spec in metrics.items()
    )


class ContextAssembler:
    """Builds role-filtered context with hard budget trimming.

    Priority (first to drop): history -> memory -> RAG extras -> glossary ->
    schema. Metric definitions and permission/time facts are never dropped.
    """

    def __init__(self, catalog: SemanticCatalog, settings: Settings) -> None:
        self.catalog = catalog
        self.settings = settings

    def assemble(
        self,
        question: str,
        user: UserContext,
        *,
        history: Sequence[dict[str, Any]] | None = None,
        memories: Sequence[MemorySnippet] | None = None,
        rag_hits: Sequence[RagHit] | None = None,
    ) -> AssembledContext:
        accessible: dict[str, MetricSpec] = self.catalog.accessible_metrics(user.roles)
        selected = self.catalog.search_metrics(question, user.roles, top_k=6)
        selected_names = [name for name, _spec, _score in selected]
        selected_metrics = {name: accessible[name] for name in selected_names}

        tables = self.catalog.related_tables(selected_names) or sorted(
            self.catalog.bundle.warehouse.tables
        )
        schema = self.catalog.schema(selected_names)
        glossary = self.catalog.search_glossary(question, roles=user.roles)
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
        for hit in (rag_hits or [])[:5]:
            citations.append(
                ContextEvidence(
                    source_type=hit.source_type,
                    source_id=hit.source_id,
                    title=hit.title,
                    snippet=hit.text[:300],
                    score=hit.score,
                )
            )
        for memory in memories or []:
            citations.append(
                ContextEvidence(
                    source_type="memory",
                    source_id=str(memory.id),
                    title=f"{memory.scope} memory",
                    snippet=memory.content[:300],
                    score=0,
                )
            )

        other_metrics = {
            name: spec for name, spec in accessible.items() if name not in selected_metrics
        }
        metric_text = render_metrics(selected_metrics)
        if other_metrics:
            metric_text += (
                "\n\n其他可用指标（仅摘要；如需完整口径请选择）：\n"
                + _render_compact_metrics(other_metrics)
            )
        schema_text = _render_schema(schema)
        joins_text = _render_joins(self.catalog, tables)
        glossary_text = _render_glossary(glossary)
        history_text = _render_history(history)
        memory_text = _render_memories(memories)
        rag_text = _render_rag(rag_hits)
        budget = self.settings.context_token_budget
        warnings: list[str] = []

        def _estimate() -> int:
            return estimate_tokens(
                question
                + metric_text
                + schema_text
                + joins_text
                + glossary_text
                + history_text
                + memory_text
                + rag_text
            )

        token_estimate = _estimate()
        if token_estimate > budget and history_text:
            history_text = ""
            warnings.append("history dropped to fit context budget")
            token_estimate = _estimate()
        if token_estimate > budget and memory_text:
            memory_text = ""
            warnings.append("memory dropped to fit context budget")
            token_estimate = _estimate()
        if token_estimate > budget and rag_text:
            rag_text = _render_rag(rag_hits, limit=2)
            warnings.append("RAG evidence truncated to fit context budget")
            token_estimate = _estimate()
        if token_estimate > budget and glossary_text:
            glossary_text = ""
            warnings.append("glossary dropped to fit context budget")
            token_estimate = _estimate()
        if token_estimate > budget:
            allowed_chars = max(
                1000,
                budget * 2
                - len(question)
                - len(metric_text)
                - len(joins_text)
                - len(history_text)
                - len(memory_text)
                - len(rag_text),
            )
            schema_text = schema_text[:allowed_chars]
            warnings.append("schema truncated to fit context budget")
            token_estimate = _estimate()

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
            history_text=history_text,
            memory_text=memory_text,
            rag_text=rag_text,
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
        token_estimate = estimate_tokens(
            context.question
            + metric_text
            + schema_text
            + joins_text
            + context.glossary_text
            + context.history_text
            + context.memory_text
            + context.rag_text
        )
        return context.model_copy(
            update={
                "metrics": chosen,
                "tables": tables,
                "metric_text": metric_text,
                "schema_text": schema_text,
                "joins_text": joins_text,
                "citations": citations,
                "token_estimate": token_estimate,
            }
        )
