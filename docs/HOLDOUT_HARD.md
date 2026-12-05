# Holdout and hard evaluation report

Date: 2026-12-01
Prompt: `v2.2`
Model: `deepseek-chat`, temperature 0
Retrieval: hybrid BM25 + Chroma, admin user
Runs: 3 per suite

## Why these suites

The 80-case `full` suite has been used for fixes and prompt decisions, so 80/80
is not evidence of generalization. These suites are separate:

- **Holdout 30**: new time windows, dimensions and metric combinations. It was
  created before the final runs and was not used to change Agent prompts.
- **Hard 20**: multi-step comparisons, CTEs, windows, anti-joins and metric
  semantics. It is a single-turn SQL regression suite; the business suite is the
  gate for multi-agent work.

All expected results are computed by executing hand-written gold SQL against
the seeded DuckDB snapshot. Gold replay is 30/30 and 20/20.

## Results

### Holdout 30

| Run | Passed | Execution | Valid SQL | Blocked | Clarify | Refusal | Avg | P95 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 29/30 | 1.0 | 1.0 | 1.0 | 0.5 | 1.0 | 1929 ms | 2661 ms |
| 2 | 29/30 | 1.0 | 1.0 | 1.0 | 0.5 | 1.0 | 1966 ms | 3240 ms |
| 3 | 29/30 | 1.0 | 1.0 | 1.0 | 0.5 | 1.0 | 1930 ms | 2578 ms |

**All row-producing cases passed in every run.** The only failure is one
ambiguity case.

### Hard 20

| Run | Passed | Execution | Valid SQL | Blocked | Clarify | Avg | P95 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | 19/20 | 0.9444 | 1.0 | 1.0 | 1.0 | 2253 ms | 2988 ms |
| 2 | 19/20 | 0.9444 | 1.0 | 1.0 | 1.0 | 2136 ms | 2619 ms |
| 3 | 19/20 | 0.9444 | 1.0 | 1.0 | 1.0 | 2151 ms | 2575 ms |

The hard suite has no `unsupported` case, so its `refusal_rate` is not
applicable (reported as 0.0).

## Failure taxonomy

| Suite | Taxonomy | Run-level count | Unique case |
|---|---|---:|---|
| holdout | ambiguous_not_clarified | 3/3 | `h-amb-002` |
| hard | aggregation_semantics | 3/3 | `x-agg-004` |

No SQL guard, permission, security or unsupported-refusal failures occurred.

### `h-amb-002` — false refusal

> 最近的销售表现怎么样？

The question is business-related but does not name a metric. The current
`unknown + no metrics` gate refuses it instead of asking for the metric/time
range. This is a real single-agent behavior bug, not a multi-step failure.

### `x-agg-004` — wrong aggregation level

> 2025 年周末和工作日的日均 GMV 分别是多少？用 weekend / weekday 标注。

The agent generated `SUM(pay_amount)` grouped by day type, not the average of
daily GMV. This is an aggregation-semantics error; the rest of the complex SQL
cases (quarter comparisons, CTE rates, window shares, anti-join, top category
per channel) passed.

## Test corrections before the final baseline

These were test-quality corrections, not Agent/prompt changes:

- Removed ties/ambiguous ordering: top-2 categories, top-3 channels, explicit
  secondary sort keys.
- Made the weekly case explicitly "Monday-start date" and matched gold's
  timestamp/date representation.
- Replaced a holdout case using `new_user_count` by `user_level` (dimension not
  declared for that metric) with `region`.
- Changed one duplicate holdout question.
- Hard gold now returns only the columns the question asks for (removed extra
  amount/count columns), uses percentage points where the question says
  percentage, and uses explicit `weekend/weekday` labels.
- Replaced an undefined "users with >=3 orders" hard case with user-level
  repurchase rate; replaced the new/old refund-rate label case with
  new-customer refund rate.

No Agent prompt or code was changed between the final holdout/hard runs.


## Post-fix regression

After the single-agent foundation fixes (result synthesis, follow-up metric
inference, clarify/refuse policy, default time window, channel glossary):

- `full`: **80/80**, avg 1535 ms, P95 2355 ms.
- `holdout`: **30/30** in all three post-fix runs (avg 1447-1587 ms,
  P95 1851-2174 ms).
- `hard`: **20/20** in all three post-fix runs (avg 1642-1829 ms,
  P95 2053-2398 ms).

The previously failing `h-amb-002` and `x-agg-004` now pass. This does not
weaken the need for the business suite: holdout/hard are still single-turn
SQL-shaped cases. The business suite remains the gate for multi-agent.

## Auto routing mode (2026-12-04)

Final code `v2.2+multi.9`:

| Suite | Forced single | Auto (default) | Forced multi |
|---|---:|---:|---:|
| full (80) | 80/80, 1580/2589 ms | **80/80**, 1630/2218 ms | **80/80**, 2140/3246 ms |
| holdout (30) | 30/30, 1778/2381 ms | **30/30**, 1385/2120 ms | **30/30**, 2421/3539 ms |
| hard (20) | 20/20, 2082/2904 ms | **20/20**, 1864/2485 ms | **20/20**, 2823/3456 ms |

An early multi routing gate was too broad and regressed hard to 13/20 by
sending pure comparisons to the planner. The gate now requires an analysis
marker; pure lookups/comparisons stay single. Auto and forced multi both use
this gate. See [MULTI_AGENT.md](MULTI_AGENT.md).

These numbers were measured with `deepseek-chat` and the pre-template multi
runner. After switching to `deepseek-flash` + deterministic plan templates, the
final merge gate reran all suites: full 80/80 (avg 1089 ms, P95 1852 ms),
holdout 30/30 (1225 / 2508), hard 20/20 (1350 / 1944), business 24/24.

## Conclusion

- **Generalization is good**: initially 29/30 holdout and 19/20 hard; after the
  business foundation fixes, 30/30 and 20/20 in three runs.
- **These suites alone did not justify multi-agent**, because they are
  single-turn SQL-shaped cases. The 24-case business suite did: single 11/24 vs
  auto 24/24 in three runs.
- **Auto routing is the default**: simple lookups stay single; attribution,
  trade-off and follow-ups use multi. Forced `single`/`multi` remain for
  comparison.
- Next improvements: reduce multi-agent latency (planner/observer prompt size,
  parallel sub-queries) while keeping the business pass rate.

## Reproduction

```bash
python scripts/build_holdout_hard_suites.py
python -m app.evals.refresh_expected --suite holdout
python -m app.evals.refresh_expected --suite hard

python -m app.evals.run --suite holdout --mode agent
python -m app.evals.run --suite hard --mode agent

python -m app.evals.taxonomy --report app/evals/reports/<report>.json --suite holdout
```

Reports and timings are written to `app/evals/reports/` (gitignored).
