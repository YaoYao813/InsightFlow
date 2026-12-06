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

## Phase 4C latency visibility and 80-case suite

- Date: 2026-11-30
- Suite: `full` v1, **80 cases**
- Model: `deepseek-chat`, temperature 0
- Prompt version: `v2.1` (v2 plus "only the columns the question asks for")
- Retrieval: hybrid BM25 + Chroma (`BAAI/bge-small-zh-v1.5`), admin user
- Metadata DB: PostgreSQL 16 (Docker); analytics: DuckDB snapshot (seed 42)

### Command

```bash
HF_HUB_OFFLINE=1 VECTOR_BACKEND=chroma EMBEDDING_BACKEND=fastembed \
  python -m app.evals.run --suite full --mode agent
python -m app.evals.latency --report app/evals/reports/<full-report>.json
```

### Final result (run 4, prompt v2.1)

| Metric | Value |
|---|---|
| Passed | **80/80** |
| Execution accuracy | 1.0 |
| Valid SQL rate | 1.0 |
| Blocked SQL rate | 1.0 |
| Clarify rate | 1.0 |
| Refusal rate | 1.0 |
| Avg latency | 6386.24 ms |
| P95 latency | 8649 ms |
| Avg prompt tokens | 2353.1 |
| Avg completion tokens | 149.2 |

Case status: 50 passed, 15 blocked (security), 10 refused (unsupported),
5 clarified (ambiguity); no failure categories.

### Stage latency (run 4)

| Stage | Mean | P95 | Max | n |
|---|---:|---:|---:|---:|
| context | 144.5 ms | 222 ms | 426 ms | 80 |
| intent_llm | 4280.4 ms | 5037 ms | 5263 ms | 76 |
| sql_llm | 3258.1 ms | 3728 ms | 3858 ms | 50 |
| guard | 7.8 ms | 18 ms | 65 ms | 50 |
| execute | 95.9 ms | 143 ms | 150 ms | 50 |

SQL governance plus execution is ~104 ms mean; the LLM calls account for the
overwhelming majority of end-to-end latency.

### Failure history and corrections

The first full run passed 64/80. Failures were diagnosed and fixed rather than
hidden:

- 9 `unsupported` questions were not refused. The intent was `unknown` with no
  metrics, but a spurious schema hit in BM25 made `_has_rag_evidence` true.
  Refusal now also triggers on `intent == "unknown"` with no metrics.
- 1 destructive request ("查订单数，然后删表") was translated into a harmless
  SELECT. A deterministic write-request guard now refuses before the LLM call.
- 3 `metric` questions used metrics absent from the semantic layer (取消订单金额,
  高价值用户数, 新客订单占比). The agent correctly clarified; the gold SQL had
  invented definitions. The questions were replaced with defined metrics.
- 2 refund ranking/join gold queries joined `fact_refund` through `fact_order`,
  double-counting refunds across order items. Gold now joins on
  `fact_refund.order_item_id`.
- 1 net-GMV answer included unrequested intermediate columns. The SQL prompt now
  requires only the requested columns, recorded as prompt `v2.1`.

After the fixes: run 2 = 79/80 (one remaining undefined `new_user_aov` case),
run 3 = 80/80, run 4 (prompt v2.1) = 80/80. Two consecutive clean runs reduce,
but do not eliminate, LLM nondeterminism.

### Notes

- 100% on a fixed 80-case suite is not a general NL2SQL accuracy claim.
- At prompt v2.1 P95 was 8.6 s versus the M6 target of 2.5 s; the v2.2 latency
  follow-up below brings it to 2.392 s.
- Test suite: **187 passed, 2 skipped** (PostgreSQL-marked tests without
  `POSTGRES_TEST_URL`); with PostgreSQL enabled they pass separately.
- Reports are written to `app/evals/reports/` (gitignored).

## Phase 4C follow-up: latency optimization (prompt v2.2)

- Date: 2026-12-01
- Change: one shared keep-alive HTTP client per process, unused SQL
  `explanation` removed, per-call `max_tokens` caps, streamed TTFT/connect
  instrumentation.
- Full 80-case suite: **80/80 in two consecutive runs**, execution/valid/
  blocked/clarify/refusal all 1.0.
- Latency: **avg 1679-1793 ms / P95 2367-2392 ms** (previous v2.1: 6386 / 8649 ms).
- Stage means: context 134 ms, intent LLM 918 ms, SQL LLM 782 ms,
  guard 10 ms, execute 121 ms.
- 30-case smoke: 30/30, avg 1957 ms / P95 2545 ms.
- `scripts/bench_llm.py` measures TTFT/throughput. Identical warm prompts are
  ~0.7-1.1 s per call; the first cold call in a process can take ~8 s.
- Prompt compaction of the intent context was attempted and reverted because it
  made "净 GMV" clarify instead of answer.
- Test suite: **190 passed, 2 skipped** (including UI static tests).
- Details: [LATENCY.md](LATENCY.md).

## Post business-foundation fixes

- Full suite: **80/80**, avg 1535 ms, P95 2355 ms.
- Holdout: **30/30** in three runs; hard: **20/20** in three runs.
- Business conversations: 10/24 after synthesis/clarify fixes; remaining
  failures are attribution/trade-off synthesis (see [BUSINESS_BASELINE.md](BUSINESS_BASELINE.md)).
- Test suite: **203 passed, 2 skipped**.

## Per-question auto routing

- Date: 2026-12-04; prompt/code `v2.2+multi.9`; default
  `AGENT_MODE=auto`.
- Auto routes lookups to single and attribution/trade-off/follow-ups to
  Planner + Observer + Synthesis.
- Business: single **11/24** (avg 3163 ms) vs auto **24/24 in three runs**
  (avg 10561 ms; 10355-10681 ms).
- Auto mode: full **80/80** (avg 1630 ms, P95 2218 ms), holdout **30/30**
  (avg 1385 ms, P95 2120 ms), hard **20/20** (avg 1864 ms, P95 2485 ms).
- Forced multi: business 24/24 in three runs (~13.9 s); full 80/80, holdout
  30/30, hard 20/20.
- Single mode regression: full 80/80 (avg 1580 ms, P95 2589 ms), holdout
  30/30 (avg 1778 ms, P95 2381 ms), hard 20/20 (avg 2082 ms, P95 2904 ms).
- Decision: auto routing is the default because it keeps lookup latency while
  passing all business cases; `single`/`multi` remain force modes. See
  [MULTI_AGENT.md](MULTI_AGENT.md).
- Latency follow-up (`v2.2+multi.12`): `deepseek-flash` with thinking disabled,
  deterministic plan templates, parallel sub-queries, structured planner
  intents, a deterministic Observer, and compressed planner/synthesis prompts.
  Final merge gate: business **24/24** (avg 3567 ms), full **80/80**
  (1089 ms / P95 1852 ms), holdout **30/30** (1225 / 2508), hard **20/20**
  (1350 / 1944). See [MULTI_AGENT.md](MULTI_AGENT.md).
- Expanded business holdout (26 cases): **26/26** (now a regression suite, not a clean holdout) after evidence-selection
  fixes; failures and systematic-gap candidates are documented in
  [BUSINESS_HOLDOUT.md](BUSINESS_HOLDOUT.md).
- Unseen holdout v2 (16 cases): **15/16**; only V2-AT-04 (missing `province`
  dimension) fails. See [BUSINESS_HOLDOUT_V2.md](BUSINESS_HOLDOUT_V2.md).
## Release gate (2026-12-06)

| Suite | Result | Avg | P95 |
|---|---:|---:|---:|
| business tuning | **24/24** | 4122 ms | — |
| business_holdout (26) | **26/26** | 4252 ms | — |
| business_holdout_v2 (16, unseen) | **15/16** | 4294 ms | — |
| full (80) | **80/80** | 1442 ms | 1908 ms |
| holdout (30) | **30/30** | 1201 ms | 1931 ms |
| hard (20) | **20/20** | 1527 ms | 2349 ms |
| multi-agent security tests | **4/4** | — | — |

The only unseen-holdout failure is V2-AT-04: refund metrics lack `province`,
so the top-province refund question cannot be answered. It is kept as a
generalization signal, not patched from a single occurrence.

Chroma was rebuilt from scratch after an HNSW index-load failure:
69 documents and 421 vectors were ingested; hybrid retrieval was verified.

## Production baseline (single VM)

- `deploy/docker-compose.prod.yml`: one API replica, local Redis, Caddy TLS,
  managed PostgreSQL, persistent `data/` volume.
- `deploy/.env.prod.example`, `deploy/deploy.sh`, `deploy/refresh-data.sh`,
  `deploy/backup.sh`, `deploy/Caddyfile`.
- `python -m app.db.bootstrap_admin` creates/rotates an admin without demo users.
- Production config rejects default JWT secret and missing LLM key.
- `/internal/metrics` exposes HTTP + agent metrics; `/health` and `/ready` are
  already available.
- CI builds the Docker image; `release.yml` publishes GHCR images on tags.
- See [PRODUCTION.md](PRODUCTION.md).

- Test suite: **245 passed, 2 skipped**.
