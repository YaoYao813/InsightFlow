# Phase 4A: keyword RAG, context v2 and layered memory

## Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Embeddings | **None in 4A** | corpus is small; BM25 + synonyms is cheap and deterministic |
| Vector store | Chroma reserved for 4B | revisit only if Recall@5 or Q-SQL retrieval misses target |
| Refusal | explicit `refusal` event + `status=refused` | distinguish "don't know" from clarification/error |
| Memory | L1 + L2 + L3 | L4 vector memory deferred |

## Corpus and storage

- Canonical truth: semantic YAML, Markdown docs, curated Q-SQL YAML and PostgreSQL metadata.
- `rag_document` / `rag_chunk` store chunk text, hash, ACL roles, data source and version.
- Ingest is idempotent and prunes removed sources:

  ```bash
  python -m app.rag.ingest
  ```

- Evaluation fixtures (`TEST_PLAN.md`, `docs/BASELINE.md`), API examples and README are
  excluded from the retrieval corpus to avoid eval leakage. Q-SQL examples are
  deliberately different from smoke questions.

## Chunking

| Content | Chunk | Overlap |
|---|---|---|
| metric / glossary / table | one entry | 0 |
| Markdown docs | heading + block, target 600 chars | 80 chars for prose |
| Q-SQL | one question+SQL pair | 0 |

Tables and fenced code stay intact; chunks carry title/section breadcrumbs.

## Retrieval

- Tokenization: ASCII words/identifiers + CJK bigrams (plus short CJK runs).
- BM25 (`k1=1.2`, `b=0.75`) over title + section + text.
- Query normalization: NFKC, punctuation, glossary synonyms, metric display names,
  bounded edit-distance correction for long ASCII identifiers.
- Filters: role ACL + data source, applied before returning hits.
- Top-K hits are injected into prompt v2 as evidence and citations.

## Refusal

- Deterministic gate after intent parsing: if no metric and no metric/schema/
  glossary/Q-SQL retrieval evidence, return `refusal` without SQL.
- Clarification, refusal and empty-result are distinct:
  - ambiguous -> `clarify`
  - no evidence / out of scope -> `refused`
  - executed but 0 rows -> normal no-data answer
- Refusals are persisted as `agent_run.status=refused` and audited via tool calls when applicable.

## ContextAssembler v2

Sections: system, role/time, metrics, schema, glossary, few-shot, history, memory, RAG.
Trimming order when over budget: history -> memory -> extra RAG -> glossary -> schema.
Metric definitions and permission/time facts are never dropped.
`prompt_version=v2` is recorded in eval reports.

## Memory

| Layer | Storage | Behaviour |
|---|---|---|
| L1 | `conversation/message` | latest 6 turns injected; Redis can cache later |
| L2 | `memory_item` scope=user | user preference; owner-only |
| L3 | `memory_item` scope=org/global | approved rules; admin approval |
| L4 | deferred | vector Q-SQL/documents |

Write path: `memory_candidate(pending)` -> approve/reject -> `memory_item(active)`.
Only active, unexpired memories are recalled. Candidate approval requires
`memory:approve` (admin wildcard). User memory is isolated by owner.

## Tests

- `tests/unit/test_rag_chunking.py`, `test_rag_bm25.py`, `test_rag_rewrite.py`
- `tests/integration/test_rag_ingest.py`
- `tests/evals/test_rag_retrieval.py` (Recall@5 >= 0.9 on 12 questions)
- `tests/integration/test_memory.py`
- `tests/unit/test_context.py` (RAG/memory/history + budget)
- `tests/unit/test_agent.py`, `tests/integration/test_chat.py` (refusal contract)
