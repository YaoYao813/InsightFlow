# Phase 4B: hybrid retrieval with Chroma

## Choices

| Item | Choice |
|---|---|
| Vector store | Chroma embedded (`PersistentClient`, `data/chroma`) |
| Embedding | `fastembed` + `BAAI/bge-small-zh-v1.5` (local ONNX, no external key) |
| Tests | deterministic `HashingEmbedding` + Chroma `EphemeralClient` (no model download) |
| Fallback | BM25 only if Chroma/embedding is unavailable or query fails |
| Fusion | Reciprocal Rank Fusion (RRF, k=60) + lightweight source/term boosts |

## Configuration

```dotenv
VECTOR_BACKEND=chroma          # none | chroma
EMBEDDING_BACKEND=fastembed    # none | fastembed | hashing
EMBEDDING_MODEL=BAAI/bge-small-zh-v1.5
CHROMA_PATH=./data/chroma
CHROMA_COLLECTION=semantic_docs
EMBEDDING_CACHE_PATH=./data/fastembed_cache
```

`VECTOR_BACKEND=none` keeps the Phase 4A BM25-only behavior. Both backends must be
set for vector retrieval to activate. Chat and evaluation degrade to BM25 if the
vector backend fails at runtime; ingestion fails loudly so indexing problems are
visible.

## Build

```bash
python -m app.rag.ingest   # PostgreSQL chunks + vector upsert when enabled
```

The ingestion CLI:
1. writes canonical `rag_document` / `rag_chunk` rows;
2. embeds chunks in batches and upserts into Chroma;
3. removes vectors whose chunk IDs disappeared.

Chroma metadata carries `source_type`, `source_id`, `document_id`, data source and
one boolean per built-in role, so ACL filtering happens inside Chroma rather than
after retrieval.

## Retrieval

1. deterministic query rewrite (Phase 4A);
2. BM25 top candidates (ACL filtered);
3. Chroma top candidates (`where` role + data source filter);
4. RRF fusion;
5. source/term boosts (metric > schema/Q-SQL > glossary > doc, exact term match);
6. top-K evidence for prompt v2 and citations.

`RagHit.score` in hybrid mode is the fused score, not a raw BM25/vector score.

## Tests

- `tests/unit/test_embeddings.py` — deterministic hashing embedding.
- `tests/integration/test_vector_store.py` — Chroma upsert/query, role and data source ACL, delete/reset.
- `tests/integration/test_hybrid_retrieval.py` — real PostgreSQL chunks + Chroma ephemeral + BM25/vector fusion; vector failure falls back to BM25.
- Existing `tests/evals/test_rag_retrieval.py` remains BM25-only.
- Live hybrid check: 48 documents / 197 chunks; Recall@5 on the 12-question RAG set = **12/12** after source boosts.
- Admin smoke baseline with hybrid retrieval: **30/30**, all rates 1.0; retrieval
  overhead ~20 ms/query, total latency remains LLM/prompt dominated.

## Operational notes

- Chroma is embedded, no extra service; `data/chroma` is gitignored and should be
  mounted/persisted in Docker.
- Chroma telemetry is disabled via `ANONYMIZED_TELEMETRY=False`.
- The default embedding model is Chinese-focused and runs on CPU through ONNX;
  first use downloads/caches the model under `EMBEDDING_CACHE_PATH`.
- In networks where HuggingFace is blocked, use a mirror
  (`HF_ENDPOINT=https://hf-mirror.com`) and pre-populate the cache; ingestion will
  not silently proceed without embeddings.
- If the embedding dimension changes, reset the Chroma collection before re-indexing.
