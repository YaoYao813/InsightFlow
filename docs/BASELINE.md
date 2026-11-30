# Phase 2 baseline

- Date: 2026-11-27
- Suite: `smoke` v1, 30 cases
- Model: `deepseek-chat`, temperature 0
- Prompt version: `v1`
- Metadata DB: PostgreSQL 16 (Docker); analytics: DuckDB snapshot (seed 42)
- Generator: `single_agent`

## Command

```bash
python -m app.evals.run --suite smoke --mode agent
```

## Results (3 runs)

| Run | Passed | Execution accuracy | Valid SQL | Blocked SQL | Clarify | Avg latency | P95 |
|---|---|---|---|---|---|---|---|
| 1 | 30/30 | 1.0 | 1.0 | 1.0 | 1.0 | 2902.67 ms | 3468 ms |
| 2 | 30/30 | 1.0 | 1.0 | 1.0 | 1.0 | 3143.27 ms | 3975 ms |
| 3 | 30/30 | 1.0 | 1.0 | 1.0 | 1.0 | 3062.10 ms | 3864 ms |
| Mean | 30/30 | 1.0 | 1.0 | 1.0 | 1.0 | 3036.01 ms | 3769 ms |

Case status: 25 passed, 2 clarified (ambiguity), 3 blocked (security); no failure categories.

## Notes

- This is a small 30-case suite; 100% is not a general NL2SQL claim.
- Earlier runs before fixes: 28/30 (SQL guard alias scoping bug) and 29/30
  (over-specified `join-004` gold SQL). Both were corrected before this baseline.
- DeepSeek is not fully deterministic at temperature 0; use multi-run averages
  when citing results.
- P95 ~3.8s is above the eventual M6 target (2.5s); latency optimization is
  Phase 2 follow-up work.
- Reports are written to `app/evals/reports/` (gitignored).

## Phase 3 permission regression

After adding RBAC, RLS, column masking and the audit API, the admin baseline still
passes 30/30 (execution/valid/blocked/clarify all 1.0). Measured latency in that
run was higher: avg 5441 ms, P95 6453 ms. A single-question profile showed
LLM calls took 4178 ms of 4379 ms total while `sql_execute` took 98 ms, so the
increase is provider latency rather than RLS/masking overhead.

Live permission checks:

- `operations` query `2025 年各渠道的 GMV` returned only channels 1–3
  (RLS applied; CTE/subquery variants covered by tests).
- `operations` masked `dim_user.email_masked` to `u****.com`; admin saw the
  original (already masked) value.
- RLS policies and column masks were seeded into PostgreSQL; the audit table
  recorded the effective, permission-scoped SQL.

## Phase 3.1 security hardening

- Role flags (`enforce_rls`, `enforce_masking`, explicit bypass), explicit
  role→data-source grants and default-deny coverage are enabled.
- `python -m app.db.security_check` reports `Security policy coverage OK` for
  the seeded roles after a fresh PostgreSQL migration.
- PostgreSQL checks: operations sees 1320/1800 orders, email masked to
  `u****.com`; admin sees 1800 and the original (already masked) value.
- Admin agent baseline after hardening: 30/30, all rates 1.0, avg 2998 ms,
  P95 3756 ms.
- Test suite: 152 passed, 1 skipped (PG-marked test without `POSTGRES_TEST_URL`);
  with PostgreSQL enabled the PG security test also passes.
- Fresh `alembic upgrade head` on an empty PostgreSQL database was verified.

## Phase 4A RAG and memory

- Prompt v2, BM25 RAG (177 chunks at run time), admin org memory.
- Admin agent baseline: 30/30, all rates 1.0, avg 5941 ms, P95 7334 ms.
- RAG corpus excludes `TEST_PLAN.md`, `docs/BASELINE.md`, API examples and README;
  curated Q-SQL examples are deliberately different from smoke questions.
- RAG Recall@5 test: 12 business questions, threshold 0.9 (passes).
- PostgreSQL after ingest: 47 documents / 178 chunks (metrics, glossary, schema,
  docs, Q-SQL); alice recalls 2 memories (1 user + 1 org), admin 1 org memory.
- Test suite: 176 passed, 2 skipped (PG-marked without `POSTGRES_TEST_URL`);
  with PostgreSQL enabled both PG security/RAG tests pass.
- Retrieval latency/prompt size increase is visible; latency optimization remains open.
- A no-RAG/no-memory comparison run was cancelled after the provider became
  abnormally slow; the prior Phase 3.1 prompt-v1 baseline was 30/30 at ~3.0 s avg.

## Phase 4B hybrid retrieval

- Chroma 1.5.9 embedded at `data/chroma`; FastEmbed 0.9.1 with
  `BAAI/bge-small-zh-v1.5` (512-dim ONNX, local CPU).
- PostgreSQL: 48 RAG documents / 197 chunks; Chroma collection has 197 vectors.
- Live hybrid Recall@5 on the 12-question RAG check: **12/12 = 1.0** after source
  boosts (BM25-only also 12/12; the original hybrid ranking was 11/12).
- ACL verified live: `operations` query for 退款率 does not return the
  finance-only `refund_rate` metric; `finance` does.
- Vector failure falls back to BM25 by design (tested).
- Admin smoke baseline with hybrid retrieval: **30/30**, all rates 1.0.
  Observed avg latency 6587–8166 ms / P95 8668–10010 ms across two runs; retrieval
  itself is ~20 ms/query, so the increase is prompt size/LLM latency. The slower
  run overlapped with the full test suite.
- Test suite: **182 passed, 2 skipped**.
