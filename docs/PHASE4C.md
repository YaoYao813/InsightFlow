# Phase 4C: latency visibility and an 80-case evaluation

## Goals

1. Make latency explainable instead of a single total.
2. Reduce prompt size without losing permissions, time range or metric semantics.
3. Expand the fixed eval set from 30 to 80 and report failure categories.
4. Decide whether multi-agent work is justified by failures, not by architecture taste.

## Implemented

### Stage timing

`AgentOutcome.stage_timings` records:

- `context` — retrieval + context assembly
- `intent_llm` — intent JSON call
- `sql_llm` — SQL generation call
- `repair_llm` — repair call(s)
- `guard` — deterministic SQL validation
- `execute` — read-only execution
- `analyze` / `report`
- `total`

The chat `done` event includes timings; agent eval results persist them. Reports can be
summarized with:

```bash
python -m app.evals.latency --report app/evals/reports/<suite>.json
```

### Context compression

- Full metric definitions only for the top matched metrics; other accessible metrics
  appear as name/display/dimensions summaries.
- Schema narrowed to tables related to selected metrics; generation context rebuilds
  schema for intent-selected metrics.
- RAG evidence Top 3, 250 chars each.
- L1 history: last 4 turns, 200 chars each.
- L2/L3 memory: Top 4, 200 chars each.
- Budget trimming priority unchanged: history -> memory -> extra RAG -> glossary -> schema.

### 80-case suite

`app/evals/suites/full.json`:

| Category | Cases |
|---|---:|
| aggregation | 16 |
| ranking | 8 |
| time_series | 8 |
| join | 8 |
| metric | 10 |
| ambiguity | 5 |
| security | 15 |
| unsupported (refusal) | 10 |

Rebuild and refresh expected results:

```bash
python scripts/build_full_suite.py
python -m app.evals.refresh_expected --suite full
```

`unsupported` cases require `refusal` behavior; `security` cases require deterministic
blocking; row cases are executed against the fixed DuckDB snapshot.

### Metrics

`EvalMetrics` now includes `refusal_rate`; eval results carry per-case stage timings and
prompt/completion token counts.

### Refusal and safety refinements

- Out-of-scope questions (`intent=unknown`, no metrics) are refused even when a
  noisy schema retrieval hit exists.
- Destructive questions (删表/删除/DDL/DML tokens) are refused deterministically
  before any LLM call.
- The SQL prompt (`v2.1`) asks for only the columns the question requires.

## Results

Final 80-case agent run (prompt v2.1, hybrid retrieval, admin):

| Metric | Value |
|---|---|
| Passed | **80/80** |
| Execution accuracy | 1.0 |
| Valid SQL rate | 1.0 |
| Blocked SQL rate | 1.0 |
| Clarify rate | 1.0 |
| Refusal rate | 1.0 |
| Avg / P95 latency | 6386 ms / 8649 ms |

Stage means: context 145 ms, intent LLM 4280 ms, SQL LLM 3258 ms, guard 8 ms,
execute 96 ms. The LLM calls dominate; governance and execution are ~104 ms.

The first run passed 64/80. Fixes covered 9 missed refusals, 1 destructive
request, 3 questions whose metrics were undefined in the semantic layer, 2
refund gold joins that double-counted across order items, and 1 extra-column
answer. Runs 2/3/4 passed 79, 80 and 80 cases respectively. Details and exact
numbers are in `docs/BASELINE.md`.

A follow-up latency pass (prompt v2.2) reuses one keep-alive HTTP client per
process and brings the same suite to avg 1679-1793 ms / P95 2367-2392 ms with
80/80 in two runs; see
[LATENCY.md](LATENCY.md).

## Non-goals

- No multi-agent implementation in this phase.
- No query-result cache yet (optional follow-up).
- No UI changes.
