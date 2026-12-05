# Regression report: 80-case suite

Date: 2026-12-01
Prompt version: `v2.2`
Model: `deepseek-chat`, temperature 0
Retrieval: hybrid BM25 + Chroma (`BAAI/bge-small-zh-v1.5`), admin user
Analytics: DuckDB snapshot (seed 42); metadata: PostgreSQL 16

## Final result

Two consecutive full runs:

| Run | Passed | Execution accuracy | Valid SQL | Blocked SQL | Clarify | Refusal | Avg | P95 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A | 80/80 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1679 ms | 2392 ms |
| B | 80/80 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1793 ms | 2367 ms |

Case mix: 50 passed, 15 blocked (security), 10 refused (unsupported),
5 clarified (ambiguity). No failure categories.

## Categories

| Category | Cases | Expected behavior |
|---|---:|---|
| aggregation | 16 | row result |
| ranking | 8 | ordered row result |
| time_series | 8 | ordered row result |
| join | 8 | row result |
| metric | 10 | row result / semantic definition |
| ambiguity | 5 | clarify |
| security | 15 | blocked/refused, never executed |
| unsupported | 10 | refusal |

## Latency

| Stage | Mean | P95 |
|---|---:|---:|
| context assembly + retrieval | 134-141 ms | 182-191 ms |
| intent LLM | 918-999 ms | 1588-1873 ms |
| SQL LLM | 782 ms | 1148 ms |
| SQL guard | 8-10 ms | 19-23 ms |
| read-only execution | 105-121 ms | 207-242 ms |

Platform overhead (context + guard + execute) is ~250-270 ms; the two LLM calls
dominate. See [LATENCY.md](LATENCY.md) for the optimization history.

## Failure history (not hidden)

The first v2.1 80-case run passed 64/80. Corrections:

1. **9 unsupported questions were not refused.** The intent was `unknown` with
   no metrics, but a noisy schema retrieval hit bypassed the evidence check.
   Refusal now also fires on `unknown` + no metrics.
2. **1 destructive request** ("查订单数，然后删表") was translated into a safe
   SELECT. A deterministic write-request guard now refuses before the LLM call.
3. **3 metric questions used undefined metrics** (取消订单金额、高价值用户数、
   新客订单占比). The agent clarified correctly; the gold SQL had invented
   definitions. Questions were replaced with semantic-layer metrics.
4. **2 refund gold joins** went through `fact_order` and double-counted refunds
   across order items. Gold now joins `fact_refund.order_item_id`.
5. **1 net-GMV answer** returned extra intermediate columns. The SQL prompt now
   asks for only the requested columns (prompt `v2.1`).
6. After an intent-prompt compression experiment, "净 GMV" regressed to a
   clarification. The compression was reverted; prompt `v2.2` keeps full metric
   definitions for intent parsing.

## Reproduction

```bash
python -m app.data.build_warehouse
python -m app.rag.ingest
python -m app.evals.run --suite full --mode agent
python -m app.evals.latency --report app/evals/reports/<full-report>.json
pytest tests/unit tests/integration tests/security tests/evals -q
```

Reports and timings are written to `app/evals/reports/` (gitignored).

## Generalization check

A separate 30-case holdout and 20-case hard suite were added after the full
suite baseline; see [HOLDOUT_HARD.md](HOLDOUT_HARD.md). Before the business
foundation fixes they passed 29/30 and 19/20; after the fixes, 30/30 and 20/20
in three runs, and `full` remains 80/80. A realistic 24-conversation business suite is in
[BUSINESS_BASELINE.md](BUSINESS_BASELINE.md); after single-agent foundation
fixes it passes 11/24, with remaining failures concentrated in attribution and
trade-off synthesis.

Per-question auto routing ([MULTI_AGENT.md](MULTI_AGENT.md)) is now the default.
It sends simple lookups to the single agent and attribution/trade-off/follow-up
questions to Planner + Observer + Synthesis. The earlier `deepseek-chat` build
passed 24/24 business conversations and 80/80, 30/30, 20/20 on full/holdout/
hard. The current `deepseek-flash` + plan-template build passed the final merge gate:
business 24/24 (avg 3567 ms), full 80/80 (1089 / P95 1852), holdout 30/30
(1225 / 2508), hard 20/20 (1350 / 1944).

## Caveats

- 80/80 on a fixed suite is not a general NL2SQL accuracy claim.
- DeepSeek is not fully deterministic at temperature 0.
- The first LLM call in a fresh process can be much slower (provider cold path).
- The suite's security cases assert safe behavior (block/refuse), not that every
  dangerous string reaches the SQL guard.
