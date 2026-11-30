"""Build and ingest the RAG knowledge base.

Usage:
    python -m app.rag.ingest [--no-docs] [--no-prune]
"""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
from pathlib import Path

import yaml
from sqlalchemy import select

from app.core.config import PROJECT_ROOT, get_settings
from app.core.errors import AppError
from app.db.models import DataSource
from app.db.session import dispose_engine, get_sessionmaker
from app.rag.chunking import (
    ChunkDraft,
    DocumentDraft,
    build_semantic_documents,
    chunk_markdown,
)
from app.rag.embeddings import build_embedding_client
from app.rag.indexer import index_chunks
from app.rag.repository import IngestStats, RagRepository
from app.rag.vector_store import build_vector_store
from app.semantic.loader import load_validated_bundle
from app.semantic.models import BUILTIN_ROLES

QUERY_EXAMPLES_PATH = PROJECT_ROOT / "app" / "rag" / "query_examples.yaml"
# Keep evaluation fixtures and operator docs out of the retrieval corpus.
EXCLUDED_DOCS = {
    "CLAUDE.md",
    "TEST_PLAN.md",
    "DEVELOPMENT_PLAN.md",
    "API.md",
    "README.md",
    "BASELINE.md",
}


def _all_roles() -> list[str]:
    return sorted(BUILTIN_ROLES)


def build_query_example_documents(path: Path = QUERY_EXAMPLES_PATH) -> list[DocumentDraft]:
    if not path.exists():
        return []
    payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    examples = payload.get("examples", [])
    documents: list[DocumentDraft] = []
    for index, example in enumerate(examples):
        question = str(example.get("question", "")).strip()
        sql = str(example.get("sql", "")).strip()
        if not question or not sql:
            continue
        text = f"历史问题：{question}\nSQL：{sql}\n说明：{example.get('explanation', '')}"
        documents.append(
            DocumentDraft(
                source_type="query_example",
                source_id=f"qsql-{index + 1:03d}",
                title=question[:80],
                access_roles=list(example.get("roles") or _all_roles()),
                chunks=[
                    # Keep question and SQL in one chunk.
                    ChunkDraft(text=text, section="Q-SQL")
                ],
            )
        )
    return documents


def build_doc_documents(docs_root: Path = PROJECT_ROOT) -> list[DocumentDraft]:
    paths = sorted(
        path
        for path in list(docs_root.glob("*.md")) + list((docs_root / "docs").glob("*.md"))
        if path.name not in EXCLUDED_DOCS
    )
    documents: list[DocumentDraft] = []
    for path in paths:
        text = path.read_text(encoding="utf-8")
        heading = re.search(r"^#\s+(.+)$", text, flags=re.MULTILINE)
        title = heading.group(1).strip() if heading else path.stem
        chunks = chunk_markdown(text, title=title)
        if not chunks:
            continue
        relative = path.relative_to(docs_root).as_posix()
        documents.append(
            DocumentDraft(
                source_type="doc",
                source_id=relative,
                title=title,
                access_roles=_all_roles(),
                chunks=chunks,
            )
        )
    return documents


def build_all_documents(
    *,
    semantic_dir: Path,
    docs_root: Path = PROJECT_ROOT,
    include_docs: bool = True,
) -> list[DocumentDraft]:
    bundle = load_validated_bundle(semantic_dir)
    documents = build_semantic_documents(bundle)
    documents.extend(build_query_example_documents())
    if include_docs:
        documents.extend(build_doc_documents(docs_root))
    return [document for document in documents if document.chunks]


async def _ingest(
    documents: list[DocumentDraft],
    *,
    prune: bool,
) -> tuple[IngestStats, int]:
    settings = get_settings()
    factory = get_sessionmaker(settings)
    try:
        async with factory() as session:
            source = (
                await session.execute(select(DataSource).where(DataSource.name == "local_duckdb"))
            ).scalar_one_or_none()
            if source is None:
                raise AppError("data source local_duckdb not found; run app.db.init")
            repository = RagRepository(session)
            stats = await repository.ingest(
                documents,
                data_source_id=source.id,
                prune=prune,
            )
            await session.commit()
            vector_count = 0
            if settings.vector_enabled:
                embedding = build_embedding_client(settings)
                vector_store = build_vector_store(settings)
                if embedding is None or vector_store is None:
                    raise AppError(
                        "vector backend requires both VECTOR_BACKEND and EMBEDDING_BACKEND"
                    )
                records = await repository.load_chunks()
                vector_count = await asyncio.to_thread(
                    index_chunks,
                    records,
                    embedding=embedding,
                    store=vector_store,
                )
            return stats, vector_count
    finally:
        await dispose_engine()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ingest RAG knowledge base")
    parser.add_argument("--semantic-dir", type=Path, default=None)
    parser.add_argument("--docs-root", type=Path, default=PROJECT_ROOT)
    parser.add_argument("--no-docs", action="store_true")
    parser.add_argument("--no-prune", action="store_true")
    args = parser.parse_args(argv)
    settings = get_settings()
    semantic_dir = args.semantic_dir or settings.semantic_dir
    try:
        documents = build_all_documents(
            semantic_dir=semantic_dir,
            docs_root=args.docs_root,
            include_docs=not args.no_docs,
        )
        stats, vector_count = asyncio.run(_ingest(documents, prune=not args.no_prune))
    except AppError as exc:
        print(f"RAG ingest failed: {exc.message}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - CLI must report, not traceback
        print(f"RAG ingest failed: {exc}", file=sys.stderr)
        return 2
    print(
        f"RAG ingested {len(documents)} documents: "
        f"created={stats.created} updated={stats.updated} "
        f"skipped={stats.skipped} pruned={stats.deleted_documents} "
        f"vectors={vector_count}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
