"""In-memory semantic catalog and keyword retrieval (Phase 2, no vectors)."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from app.core.config import get_settings
from app.semantic.loader import load_validated_bundle
from app.semantic.models import GlossaryTermSpec, MetricSpec, SemanticBundle, TableSpec


def _tokens(text: str) -> list[str]:
    lowered = text.lower()
    parts = re.split(r"[\s,，。；;、:：/|()（）?？!！\"'“”]+", lowered)
    return [part for part in parts if len(part) >= 2]


class SemanticCatalog:
    """Read-only view over the semantic bundle for retrieval and prompts."""

    def __init__(self, bundle: SemanticBundle) -> None:
        self.bundle = bundle
        self._glossary_keywords = self._build_glossary_keywords()

    def _build_glossary_keywords(self) -> dict[str, list[str]]:
        keywords: dict[str, list[str]] = {}
        for term in self.bundle.glossary:
            keywords[term.term] = [term.term, *term.synonyms]
        return keywords

    @property
    def metrics(self) -> dict[str, MetricSpec]:
        return self.bundle.metrics

    def accessible_metrics(self, roles: list[str]) -> dict[str, MetricSpec]:
        """Filter metrics by role; admin sees all, others by access_roles."""
        if "admin" in roles or "admin:*" in roles:
            return dict(self.metrics)
        role_set = set(roles)
        return {
            name: spec
            for name, spec in self.metrics.items()
            if role_set.intersection(spec.access_roles)
        }

    def _metric_score(self, question: str, name: str, spec: MetricSpec) -> int:
        lowered = question.lower()
        score = 0
        if name.lower() in lowered:
            score += 8
        if spec.display_name.lower() in lowered:
            score += 8
        for dimension in spec.dimensions:
            if dimension.lower() in lowered:
                score += 1
        for keyword in _tokens(spec.description):
            if keyword in lowered:
                score += 1
        for term, synonyms in self._glossary_keywords.items():
            if any(value.lower() in lowered for value in synonyms) and (
                term.lower() in spec.description.lower()
                or term.lower() == spec.display_name.lower()
            ):
                score += 3
        return score

    def search_metrics(
        self,
        question: str,
        roles: list[str],
        *,
        top_k: int = 6,
    ) -> list[tuple[str, MetricSpec, int]]:
        candidates = self.accessible_metrics(roles)
        scored = [
            (name, spec, self._metric_score(question, name, spec))
            for name, spec in candidates.items()
        ]
        scored.sort(key=lambda item: (-item[2], item[0]))
        matched = [item for item in scored if item[2] > 0]
        return (matched or scored)[:top_k]

    def search_glossary(
        self,
        question: str,
        *,
        top_k: int = 6,
        roles: list[str] | None = None,
    ) -> list[GlossaryTermSpec]:
        lowered = question.lower()
        accessible = set(self.accessible_metrics(roles)) if roles is not None else None
        scored: list[tuple[int, GlossaryTermSpec]] = []
        for term in self.bundle.glossary:
            if accessible is not None:
                metric_names = {
                    name
                    for name, spec in self.metrics.items()
                    if term.term.lower() in {name.lower(), spec.display_name.lower()}
                    or any(
                        synonym.lower() in {name.lower(), spec.display_name.lower()}
                        for synonym in term.synonyms
                    )
                }
                if metric_names and not metric_names.intersection(accessible):
                    continue
            score = 0
            if term.term.lower() in lowered:
                score += 5
            for synonym in term.synonyms:
                if synonym.lower() in lowered:
                    score += 4
            for keyword in _tokens(term.definition):
                if keyword in lowered:
                    score += 1
            scored.append((score, term))
        scored.sort(key=lambda item: (-item[0], item[1].term))
        positives = [term for score, term in scored if score > 0]
        return positives[:top_k]

    def related_tables(self, metric_names: list[str]) -> list[str]:
        """Source tables + dimension tables + one-hop join neighbours."""
        names = set(metric_names)
        tables: set[str] = set()
        for name in names:
            spec = self.metrics.get(name)
            if spec is None:
                continue
            tables.add(spec.source_table)
            for dimension in spec.dimensions:
                ref = self.bundle.warehouse.dimensions.get(dimension)
                if ref and "." in ref:
                    tables.add(ref.split(".", 1)[0])
        changed = True
        while changed:
            changed = False
            for join in self.bundle.joins:
                if join.left_table in tables and join.right_table not in tables:
                    tables.add(join.right_table)
                    changed = True
                elif join.right_table in tables and join.left_table not in tables:
                    tables.add(join.left_table)
                    changed = True
        return sorted(table for table in tables if table in self.bundle.warehouse.tables)

    def schema(self, metric_names: list[str] | None = None) -> dict[str, TableSpec]:
        if metric_names:
            names = self.related_tables(metric_names)
        else:
            names = sorted(self.bundle.warehouse.tables)
        return {name: self.bundle.warehouse.tables[name] for name in names}

    def dimension_column(self, dimension: str) -> str | None:
        return self.bundle.warehouse.dimensions.get(dimension)


@lru_cache(maxsize=4)
def get_catalog(semantic_dir: Path | None = None) -> SemanticCatalog:
    """Load and validate the semantic layer once per path."""
    base = semantic_dir or get_settings().semantic_dir
    return SemanticCatalog(load_validated_bundle(base))
