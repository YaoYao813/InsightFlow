# Latency optimization: measurement and low-risk wins

Date: 2026-12-01

## Goal

Explain and reduce end-to-end query latency without changing SQL governance,
permissions or metric semantics. The project target is P95 <= 2.5 s.

## Baseline (prompt v2.1, before this work)

80-case full suite, `deepseek-chat`, hybrid retrieval, admin:

| Metric | Value |
|---|---:|
| Passed | 80/80 |
| Avg latency | 6386 ms |
| P95 latency | 8649 ms |
| Intent LLM mean | 4280 ms |
| SQL LLM mean | 3258 ms |
| Context mean | 145 ms |
| Guard + execute mean | ~104 ms |

Nearly all latency came from two sequential LLM calls. SQL governance and
execution were already negligible.

## Phase 0: instrumentation

- `LlmResponse` now carries `ttft_ms` and `connect_ms` for streamed calls.
- `OpenAICompatibleClient` supports `stream=True`, parses SSE and records time
  to response headers and first content token.
- Every LLM call logs model, stream flag, total latency, connect time, TTFT and
  token counts (no prompt/content).
- `scripts/bench_llm.py` measures representative intent and SQL prompts without
  touching PostgreSQL, DuckDB or audit tables.

Benchmark observation (same prompt repeated, warm connection):

- Intent: ~0.97-1.08 s total, TTFT ~0.65-0.71 s.
- SQL: ~0.61-0.75 s total, TTFT ~0.28-0.34 s.
- First cold call in a process: up to ~8 s.

The large cold/warm gap means latency is not only token generation. It includes
provider cold start, connection setup and provider-side caching. The benchmark
therefore reports both cold and warm numbers; a single warm repeat is not a
valid end-to-end claim.

## Phase 1: low-risk changes

1. **Reuse one `httpx.AsyncClient` per process** with keep-alive and connection
   limits. Previously every LLM call opened a new client, paying a TCP/TLS
   handshake twice per query. The app lifespan and eval runner now call
   `aclose()`.
2. **Remove the unused `explanation` field** from SQL and repair JSON, reducing
   generated tokens.
3. **Cap per-call output**: intent 400 tokens, SQL/repair 800 tokens. Normal
   answers are ~50-120 tokens; the cap only trims pathological tails.
4. **Prompt version `v2.2`** records the output-format change.
5. An attempt to shrink the intent prompt to metric names/dimensions only was
   reverted: it made "净 GMV" clarify instead of answer (metric-005). Intent
   keeps full metric definitions; connection reuse provides the latency win.

## Results (prompt v2.2)

80-case full suite:

| Metric | Before (v2.1) | After (v2.2) |
|---|---:|---:|
| Passed | 80/80 | **80/80** |
| Execution accuracy | 1.0 | 1.0 |
| Valid SQL | 1.0 | 1.0 |
| Blocked SQL | 1.0 | 1.0 |
| Clarify | 1.0 | 1.0 |
| Refusal | 1.0 | 1.0 |
| Avg latency | 6386 ms | **1679-1793 ms** |
| P95 latency | 8649 ms | **2367-2392 ms** |

Two consecutive v2.2 runs both passed 80/80: avg 1679 / P95 2392 ms and
avg 1793 / P95 2367 ms.

Stage means after the change:

| Stage | Mean | P95 |
|---|---:|---:|
| context | 134 ms | 182 ms |
| intent LLM | 918 ms | 1588 ms |
| SQL LLM | 782 ms | 1148 ms |
| guard | 10 ms | 23 ms |
| execute | 121 ms | 242 ms |

30-case smoke also passed 30/30 at avg 1957 ms / P95 2545 ms.

Both the 30-case and 80-case runs use distinct questions, so the full-suite
P95 is not an artifact of repeating one cached prompt. The first request in a
fresh process can still be slower (provider cold start).

## Commands

```bash
# Per-call TTFT / throughput benchmark (5 runs per prompt)
python scripts/bench_llm.py --runs 5 --stream

# End-to-end regression
python -m app.evals.run --suite full --mode agent
python -m app.evals.latency --report app/evals/reports/<full-report>.json

# Tests
pytest tests/unit tests/integration tests/security tests/evals -q
```

## Not implemented yet

- Deterministic intent fast path to remove the intent LLM call entirely for
  simple questions.
- Intent/SQL speculation (parallel calls).
- Query/result cache.
- Model/provider benchmark beyond the current DeepSeek endpoint.

These remain options if P95 regresses or if the first-call cold path matters
more than steady-state latency.

## Notes

- `prompt_version=v2.2` is recorded in eval reports.
- The 80-case suite is fixed; 100% is not a general NL2SQL accuracy claim.
- Reports are written to `app/evals/reports/` (gitignored).
