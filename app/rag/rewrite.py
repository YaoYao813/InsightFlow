"""Deterministic query normalization and business-term expansion."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from app.semantic.catalog import SemanticCatalog

ASCII_WORD = re.compile(r"[a-z0-9_]+")


def normalize_query(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).lower()
    normalized = re.sub(r"[\s　]+", " ", normalized)
    normalized = re.sub(r"[，,。.；;、:：/|()（）?？!！\"'“”]+", " ", normalized)
    return normalized.strip()


def _edit_distance(left: str, right: str, *, limit: int = 2) -> int:
    """Bounded Levenshtein distance; returns limit+1 when exceeded."""
    if abs(len(left) - len(right)) > limit:
        return limit + 1
    previous = list(range(len(right) + 1))
    for i, char_left in enumerate(left, start=1):
        current = [i]
        for j, char_right in enumerate(right, start=1):
            cost = 0 if char_left == char_right else 1
            current.append(
                min(
                    previous[j] + 1,
                    current[j - 1] + 1,
                    previous[j - 1] + cost,
                )
            )
        if min(current) > limit:
            return limit + 1
        previous = current
    return previous[-1]


@dataclass(frozen=True)
class RewriteResult:
    original: str
    normalized: str
    expanded: str
    matched_terms: tuple[str, ...] = field(default_factory=tuple)


class QueryRewriter:
    def __init__(self, catalog: SemanticCatalog) -> None:
        self.catalog = catalog
        self._synonyms: dict[str, str] = {}
        self._canonical_terms: set[str] = set()
        for name, metric in catalog.metrics.items():
            self._canonical_terms.add(name)
            self._canonical_terms.add(metric.display_name.lower())
        for term in catalog.bundle.glossary:
            canonical = term.term
            self._canonical_terms.add(canonical.lower())
            for value in [term.term, *term.synonyms]:
                self._synonyms[value.lower()] = canonical

    def rewrite(self, question: str) -> RewriteResult:
        normalized = normalize_query(question)
        matches: list[str] = []

        for synonym, canonical in self._synonyms.items():
            if synonym and synonym in normalized and canonical not in matches:
                matches.append(canonical)

        for metric_name, metric in self.catalog.metrics.items():
            if metric.display_name.lower() in normalized and metric_name not in matches:
                matches.append(metric_name)

        # Light fuzzy matching for ASCII identifiers (not short Chinese terms).
        known_ascii = sorted(
            {token for token in self._canonical_terms if token.isascii() and len(token) >= 4}
        )
        for word in ASCII_WORD.findall(normalized):
            if len(word) < 4 or word in known_ascii:
                continue
            for candidate in known_ascii:
                if _edit_distance(word, candidate, limit=1) == 1:
                    if candidate not in matches:
                        matches.append(candidate)
                    break

        expanded = normalized
        if matches:
            expanded = normalized + " " + " ".join(matches)
        return RewriteResult(
            original=question,
            normalized=normalized,
            expanded=expanded,
            matched_terms=tuple(matches),
        )
