"""Structure-aware chunking for semantic definitions, docs and Q-SQL."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

from app.semantic.models import BUILTIN_ROLES, SemanticBundle

MAX_CHARS = 600
OVERLAP_CHARS = 80
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$")
SENTENCE_SPLIT = re.compile(r"(?<=[。！？.!?])\s+")


@dataclass
class ChunkDraft:
    text: str
    section: str = ""
    metadata: dict = field(default_factory=dict)

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    @property
    def token_count(self) -> int:
        return max(1, len(self.text) // 2)


@dataclass
class DocumentDraft:
    source_type: str
    source_id: str
    title: str
    access_roles: list[str]
    version: str = "v1"
    chunks: list[ChunkDraft] = field(default_factory=list)

    @property
    def content_hash(self) -> str:
        joined = "\n".join(chunk.text for chunk in self.chunks)
        return hashlib.sha256((self.title + "\n" + joined).encode("utf-8")).hexdigest()


def _hard_split(text: str, max_chars: int, overlap: int) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    parts: list[str] = []
    start = 0
    while start < len(text):
        end = min(len(text), start + max_chars)
        parts.append(text[start:end])
        if end == len(text):
            break
        start = max(start + 1, end - overlap)
    return parts


def _split_blocks(lines: list[str]) -> list[tuple[str, str]]:
    """Split section lines into prose/table/code blocks."""
    blocks: list[tuple[str, str]] = []
    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        if not stripped:
            index += 1
            continue
        if stripped.startswith("```"):
            block_lines = [lines[index]]
            index += 1
            while index < len(lines):
                block_lines.append(lines[index])
                if lines[index].strip().startswith("```"):
                    index += 1
                    break
                index += 1
            blocks.append(("code", "\n".join(block_lines)))
            continue
        if stripped.startswith("|"):
            block_lines = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                block_lines.append(lines[index])
                index += 1
            blocks.append(("table", "\n".join(block_lines)))
            continue
        block_lines = []
        while index < len(lines):
            candidate = lines[index].strip()
            if not candidate or candidate.startswith("|") or candidate.startswith("```"):
                break
            block_lines.append(lines[index])
            index += 1
        if block_lines:
            blocks.append(("prose", "\n".join(block_lines).strip()))
    return blocks


def chunk_markdown(
    text: str,
    *,
    title: str,
    max_chars: int = MAX_CHARS,
    overlap: int = OVERLAP_CHARS,
) -> list[ChunkDraft]:
    """Split Markdown by headings/blocks while keeping tables/code intact."""
    sections: list[tuple[str, list[str]]] = []
    breadcrumbs: list[str] = []
    buffer: list[str] = []
    in_code = False

    def flush_section() -> None:
        if any(line.strip() for line in buffer):
            sections.append((" / ".join(breadcrumbs) or title, list(buffer)))
        buffer.clear()

    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            buffer.append(line)
            continue
        if in_code:
            buffer.append(line)
            continue
        heading = HEADING_RE.match(stripped)
        if heading:
            flush_section()
            level = len(heading.group(1))
            breadcrumbs[:] = breadcrumbs[: level - 1]
            breadcrumbs.append(heading.group(2).strip())
            continue
        buffer.append(line)
    flush_section()

    chunks: list[ChunkDraft] = []
    for section, lines in sections:
        prefix = f"[{title} / {section}]\n"
        current = ""
        current_is_prose = False
        for block_type, block_text in _split_blocks(lines):
            pieces = (
                [block_text]
                if block_type in {"table", "code"} or len(block_text) <= max_chars
                else _hard_split(block_text, max_chars, overlap)
            )
            for piece in pieces:
                candidate = f"{current}\n\n{piece}".strip() if current else piece
                if current and len(prefix) + len(candidate) > max_chars:
                    chunks.append(ChunkDraft(text=prefix + current, section=section))
                    tail = (
                        current[-overlap:]
                        if overlap and current_is_prose and block_type == "prose"
                        else ""
                    )
                    current = f"{tail}\n\n{piece}".strip() if tail else piece
                else:
                    current = candidate
                current_is_prose = block_type == "prose"
        if current:
            chunks.append(ChunkDraft(text=prefix + current, section=section))
    return chunks


def _all_roles() -> list[str]:
    return sorted(BUILTIN_ROLES)


def build_semantic_documents(bundle: SemanticBundle) -> list[DocumentDraft]:
    """One document per metric/glossary/schema entry, no overlap."""
    documents: list[DocumentDraft] = []
    for name, metric in bundle.metrics.items():
        dimensions = ", ".join(metric.dimensions) or "无"
        text = (
            f"指标：{metric.display_name}（{name}）\n"
            f"业务定义：{metric.description}\n"
            f"SQL 表达式：{metric.sql_expression}\n"
            f"来源表：{metric.source_table}\n"
            f"默认时间列：{metric.default_time_column or '无'}\n"
            f"可用维度：{dimensions}\n"
            f"负责人：{metric.owner or '无'}；可访问角色：{', '.join(metric.access_roles)}"
        )
        documents.append(
            DocumentDraft(
                source_type="metric",
                source_id=name,
                title=metric.display_name,
                access_roles=list(metric.access_roles),
                chunks=[ChunkDraft(text=text, section="指标口径")],
            )
        )

    for term in bundle.glossary:
        text = (
            f"业务术语：{term.term}\n"
            f"同义词：{', '.join(term.synonyms) or '无'}\n"
            f"定义：{term.definition}\n"
            f"示例：{term.examples or '无'}"
        )
        documents.append(
            DocumentDraft(
                source_type="glossary",
                source_id=term.term,
                title=term.term,
                access_roles=_all_roles(),
                chunks=[ChunkDraft(text=text, section="术语")],
            )
        )

    for table_name, table in bundle.warehouse.tables.items():
        columns = "\n".join(
            f"- {column_name}: {column.data_type}；{column.description or '无描述'}"
            for column_name, column in table.columns.items()
        )
        joins = [
            f"- {join.left_table} {join.condition} {join.right_table}"
            for join in bundle.joins
            if table_name in {join.left_table, join.right_table}
        ]
        text = (
            f"表：{table_name}\n"
            f"说明：{table.description or '无'}\n"
            f"列：\n{columns}\n"
            f"关联关系：\n" + ("\n".join(joins) if joins else "无")
        )
        documents.append(
            DocumentDraft(
                source_type="schema",
                source_id=table_name,
                title=table_name,
                access_roles=_all_roles(),
                chunks=[ChunkDraft(text=text, section="表结构")],
            )
        )
    return documents
