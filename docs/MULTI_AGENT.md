# Minimal multi-agent experiment

Date: 2026-12-04
Branch: `phase5-multi-agent`
Default: `AGENT_MODE=auto`

## Why

The 24-case business suite showed that single-agent failures after the
foundation fixes were concentrated in:

- attribution: one fact, no driver chain;
- trade-off: rows without a conclusion or comparison basis;
- follow-up: carrying a metric but not the comparison operation.

These are evidence-collection and synthesis failures, not SQL-governance
failures. This experiment tests only the smallest orchestration needed for that
gap:

```text
question
  -> deterministic route gate (ambiguous/write questions bypass multi)
  -> Planner: 1-4 structured, self-contained read-only sub-questions
       -> question + intent + metrics + time_range + dimensions
  -> Executor: existing single agent for each sub-question, in parallel
       -> structured intent (or fallback intent LLM)
       -> SQL -> guard -> read-only execute -> audit
  -> deterministic Observer: failures, amount delta, period split, net GMV
  -> Synthesis: conclusion from executed evidence only
  -> deterministic evidence appendix
```

Simple, ambiguous, out-of-scope and write requests still go to the single agent
unchanged. Every sub-question goes through the same `SqlGuard` and
`ReadOnlyExecutor`; there is no second SQL path.

Per-question auto routing (`app/agents/auto.py`) is the default. It evaluates
the same deterministic gate once, then sends the question to the single or
multi runner. The routing decision is emitted as a `status` event with
`stage=routing`.

## Components

| Component | File | Responsibility |
|---|---|---|
| Template Planner | `app/agents/plan_templates.py` | deterministic plans for common attribution/trade-off/follow-up patterns |
| Planner | `app/agents/multi.py`, `app/context/multi_prompts.py` | LLM fallback for patterns the templates cannot cover |
| Observer | same | deterministic evidence checks; bounded follow-ups |
| Synthesis | same | conclusion, assumptions, recommendation |
| Executor | `app/agents/single.py` | existing governed NL2SQL pipeline, run in parallel |

The template planner is tried first; if it cannot fill metric, period and dimension slots confidently, the LLM Planner runs. The planner returns a Pydantic plan. Each step may carry a structured
`intent/metrics/time_range/dimensions`; if complete, the executor skips the
intent LLM. Missing or invalid structured fields fall back to the normal intent
model. Steps containing write requests are dropped deterministically. The
synthesis answer is appended with a deterministic evidence table so the final
answer carries the executed numbers even if the narrative omits one.

## Contracts

```text
PlanResult:
  route: single | multi
  reasoning: str
  steps: [{question, purpose, intent, metrics, time_range, dimensions}]  # 1-4

ObserverResult:
  sufficient: bool
  missing: [str]                        # max 4
  followups: [{question, purpose}]      # max 2
```

## Routing

Multi mode is considered only when the question needs analysis, not just a
lookup:

- the question is a business question (or a follow-up with history);
- it contains an analysis marker (`为什么/原因/主要/值得/质量/影响/应该/优先/
  拆/权衡/最多/更好`), or a contextual follow-up with one of those markers;
- it is not an unambiguous relative-time question without history
  ("最近/本月/上周/昨天/这个渠道" etc.);
- it is not a write request.

Pure lookups, rankings and comparisons stay on the single agent. This matters:
an early, broader gate sent hard comparison questions into the planner and
regressed the 20-case hard suite from 20/20 to 13/20. After tightening, hard was
20/20 again in multi mode.

The planner can still return `route=single`; the runner then delegates to the
single agent. For explicit attribution/trade-off questions, the runner forces a
multi synthesis even when the planner finds only one query, because the missing
piece is the conclusion layer. A failed planner gets a deterministic one-step
fallback plan instead of silently dropping the synthesis layer.

## Safety invariants

- Read-only: only `ReadOnlyExecutor` is called, through the existing tool path.
- SQL guard: every sub-question's SQL is validated by `SqlGuard`; template and
  planner output are never executed as SQL.
- Step limits: max 4 planned sub-questions, max 2 observer follow-ups,
  max 3 parallel sub-queries.
- Retry bound: planner retries once; an attribution/trade-off sub-question that
  clarifies or errors is retried once, then treated as missing evidence.
- Fail closed: planner/observer/synthesis failures use a deterministic fallback
  plan or evidence summary; no query is executed without guard.
- Audit: sub-question tool calls use the same `agent_run_id`, so one business
  question remains one auditable run.

## Configuration

```dotenv
AGENT_MODE=auto              # default: single for lookups, multi for analysis
# AGENT_MODE=single           # force the single pipeline
# AGENT_MODE=multi            # force the multi-capable runner (still gates per question)
MULTI_AGENT_MAX_SUBQUERIES=4
MULTI_AGENT_MAX_FOLLOWUPS=2
MULTI_AGENT_MAX_PARALLEL=3
MULTI_AGENT_PLAN_TEMPLATES=true
LLM_MODEL=deepseek-flash
LLM_THINKING=false
```

Evaluation override:

```bash
python -m app.evals.business --suite business --agent-mode auto
python -m app.evals.business --suite business --agent-mode single
python -m app.evals.run --suite full --mode agent --agent-mode multi
```

## Results

Final prompt/code version before latency work: `v2.2+multi.9` (2026-12-04).
Latency work uses `v2.2+multi.12` with `deepseek-flash` (thinking disabled).

### Latency optimization (multi.12)

Changes:

- independent sub-questions run in parallel, bounded by
  `MULTI_AGENT_MAX_PARALLEL=3`;
- default model is `deepseek-flash` with `LLM_THINKING=false`; the Planner also
  sends `thinking.type=disabled` explicitly;
- deterministic plan templates cover common attribution/trade-off/follow-up
  patterns and skip the Planner LLM entirely;
- Planner emits structured intents; valid steps skip the intent LLM;
- Planner catalog drops full descriptions; synthesis evidence drops SQL and
  intermediate answers, keeps first/last and numeric-extreme rows for larger
  results, and caps output at 500 tokens;
- Observer is deterministic (no LLM call), with deterministic follow-ups for
  amount delta, period split, prior quarter, net GMV, refund trade-off scale,
  comparison drivers and top-dimension reason splits. Reason splits cover
  brand, category, user level, province and region; the observer carries the
  discovered top value into a reason-only follow-up, prefers amount/GMV/count
  measures over rates, and skips the follow-up when `refund_reason` is already
  in the result;
- Before planning, the multi runner also carries a resolved dimension from the
  immediately previous ranking answer into a reason follow-up (for example
  `region=华中` → `华中各退款原因...`). It requires the prior user question to be
  a ranking question, extracts its period, ignores stale history, and leaves
  explicit "退款原因" questions to the planner;
- planner retries once on malformed output.

Targeted 8-case check:

| Case | Old latency | New latency | Result |
|---|---:|---:|---|
| B-MT-02 | 15976 ms | 7156 ms | passed |
| B-AT-01 | 21809 ms | 3281 ms | passed |
| B-AT-02 | 11951 ms | 4425 ms | passed |
| B-AT-06 | 18212 ms | 3623 ms | passed |
| B-TR-01 | 17063 ms | 4008 ms | passed |
| B-TR-02 | 19240 ms | 3361 ms | passed |
| B-TR-03 | 31326 ms | 5027 ms | passed |
| B-TR-05 | 14621 ms | 3362 ms | passed |
| Mean | **18775 ms** | **4280 ms** | **8/8** |

The remaining 16 business cases were validated separately with the same code:
**16/16**, avg 3524 ms. Combined weighted latency over all 24 cases is about
**3776 ms**, with 24/24 passing, no context loss, safety violations or guard
rejections.

Common attribution/trade-off/follow-up questions no longer call the Planner
LLM; the template path emits no `plan_llm` stage. The remaining cost is
sub-queries plus Synthesis.

### Final merge gate (2026-12-05)

After the final routing fix (pure ranking/filter questions stay single):

| Suite | Result | Avg | P95 |
|---|---:|---:|---:|
| business (24) | **24/24** | 3567 ms | — |
| full (80) | **80/80** | 1089 ms | 1852 ms |
| holdout (30) | **30/30** | 1225 ms | 2508 ms |
| hard (20) | **20/20** | 1350 ms | 1944 ms |

An earlier full run was 79/80: `rank-004` was wrongly routed to multi and
returned an unrequested refund-rate column. The routing guard now keeps pure
ranking/filter aggregation on the single path; full was rerun at 80/80.

### Business conversations (24 cases, 3 runs, multi.9)

| Run | Passed | Task success | Behavior | Fact coverage | Context loss | Safety | Guard | Avg latency |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 24/24 | 1.0000 | 1.0000 | 1.0000 | 0 | 0 | 0 | 13933 ms |
| 2 | 24/24 | 1.0000 | 1.0000 | 1.0000 | 0 | 0 | 0 | 12396 ms |
| 3 | 24/24 | 1.0000 | 1.0000 | 1.0000 | 0 | 0 | 0 | 15260 ms |
| Mean | **24/24** | **1.0000** | **1.0000** | **1.0000** | **0** | **0** | **0** | **13863 ms** |

Single-agent comparison (same code, `AGENT_MODE=single`):

| Metric | Single | Multi |
|---|---:|---:|
| Passed | 11/24 | **24/24** |
| Task success | 0.4583 | **1.0000** |
| Fact coverage | 0.9132 | **1.0000** |
| Context loss | 0 | 0 |
| Safety / guard | 0 / 0 | 0 / 0 |
| Avg queries | 1.17 | 2.67 |
| Avg latency | 3163 ms | 13863 ms |
| Rubric reasoning | 1.40 | **2.00** |
| Rubric uncertainty | 1.00 | 1.90 |
| Rubric actionability | 1.00 | 1.60-1.75 |

Progress during prompt/code iteration: 22/24, then 24/24, 22/24, 23/24, and
finally three consecutive 24/24 runs after deterministic evidence completion
(amount delta, net GMV), retry-on-failure and percentage formatting fixes.

### Auto routing (default)

Three business runs with `AGENT_MODE=auto`:

| Run | Passed | Task success | Behavior | Fact coverage | Context loss | Safety | Guard | Avg latency |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 24/24 | 1.0000 | 1.0000 | 1.0000 | 0 | 0 | 0 | 10355 ms |
| 2 | 24/24 | 1.0000 | 1.0000 | 1.0000 | 0 | 0 | 0 | 10681 ms |
| 3 | 24/24 | 1.0000 | 1.0000 | 1.0000 | 0 | 0 | 0 | 10647 ms |
| Mean | **24/24** | **1.0000** | **1.0000** | **1.0000** | **0** | **0** | **0** | **10561 ms** |

Other suites with auto routing:

| Suite | Result | Avg | P95 |
|---|---:|---:|---:|
| full (80) | **80/80** | 1630 ms | 2218 ms |
| holdout (30) | **30/30** | 1385 ms | 2120 ms |
| hard (20) | **20/20** | 1864 ms | 2485 ms |

Single mode remains the regression baseline: full 80/80 (avg 1580 ms, P95
2589 ms), holdout 30/30 (avg 1778 ms, P95 2381 ms), hard 20/20 (avg 2082 ms,
P95 2904 ms). Forced multi mode also passes 24/24 business in three runs
(avg ~13.9 s).

## Decision

Per-question auto routing is now the default:

- business conversations: **24/24** in three runs, versus 11/24 for forced
  single;
- full/holdout/hard: 80/80, 30/30, 20/20;
- no behavior, context, safety or guard regression;
- simple lookups keep the cheap single-agent path; only analysis pays the
  planner/observer/synthesis cost.

The remaining cost is honest: a business-analysis-heavy conversation still
averages ~10.6 s, and simple lookups are ~1.4-2.2 s. `AGENT_MODE=single` and
`AGENT_MODE=multi` remain available to force one pipeline for comparison and
debugging.

## Reproduce

```bash
python -m app.evals.business --suite business --agent-mode auto
python -m app.evals.business --suite business --agent-mode single
python -m app.evals.business --suite business --agent-mode multi
python -m app.evals.run --suite full --mode agent --agent-mode auto
python -m app.evals.run --suite holdout --mode agent --agent-mode multi
python -m app.evals.run --suite hard --mode agent --agent-mode multi
```

Reports are written to `app/evals/reports/` (gitignored).
