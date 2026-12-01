"""Typed context passed to LLM prompts and SSE citations."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from app.core.schemas import BaseSchema
from app.semantic.models import MetricSpec

EvidenceType = Literal[
    "metric",
    "glossary",
    "schema",
    "doc",
    "query_example",
    "memory",
]


class ContextEvidence(BaseSchema):
    source_type: EvidenceType
    source_id: str
    title: str
    snippet: str
    score: int | float = 0


class AssembledContext(BaseSchema):
    """Everything the model may see for one question; no secrets/PII."""

    question: str
    roles: list[str] = Field(default_factory=list)
    metrics: dict[str, MetricSpec] = Field(default_factory=dict)
    tables: list[str] = Field(default_factory=list)
    available_dimensions: list[str] = Field(default_factory=list)
    metric_text: str = ""
    schema_text: str = ""
    joins_text: str = ""
    glossary_text: str = ""
    history_text: str = ""
    memory_text: str = ""
    rag_text: str = ""
    citations: list[ContextEvidence] = Field(default_factory=list)
    token_estimate: int = 0
    prompt_version: str = "v2.2"
    warnings: list[str] = Field(default_factory=list)
