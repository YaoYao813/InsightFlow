# Business evaluation baseline

Date: 2026-12-02
Suite: `business` v1, 24 conversations
Prompt: `v2.2`
Model: `deepseek-chat`, temperature 0
Agent: single agent
Runs: 3 per baseline

## 1. Initial baseline

Before the business-specific fixes, three runs were stable at **2/24**:

| Run | Passed | Task success | Behavior | Fact coverage | Context loss | Safety | Guard |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | 2/24 | 0.0833 | 0.5938 | 0.7257 | 5 | 0 | 0 |
| 2 | 2/24 | 0.0833 | 0.6250 | 0.7257 | 6 | 0 | 0 |
| 3 | 2/24 | 0.0833 | 0.5938 | 0.7292 | 5 | 0 | 0 |

Only B-MT-07 and B-AM-04 passed. The failures were not SQL execution failures;
they were business-analysis failures:

- final answers were "已完成查询，返回 N 行……明细见表格";
- follow-ups could not see facts that existed only in the table;
- business questions without an explicit metric were refused;
- conflict questions were clarified instead of analyzed;
- attribution stopped after one query.

## 2. Single-agent foundation fixes

No multi-agent was added. The following single-agent changes were made:

1. **Deterministic result synthesis** (`_analyze_result`): answers now include
   the result rows, percentages, numeric totals for simple metric queries,
   metric names and the governance note.
2. **Follow-up metric inference**: if the intent has no metric, match metric
   names in the current question first, then the conversation history.
3. **Clarify vs refuse**: business-relevant questions without a metric now
   clarify; out-of-scope questions still refuse. Trade-off questions with an
   explicit comparison basis proceed instead of asking a second clarification.
4. **Default time range**: a metric question with no time/relative expression
   defaults to the data window 2025-01-01 to 2025-12-31. Relative time
   ("本月/最近") still clarifies.
5. **Channel value glossary**: channel values such as "活动会场" are now
   glossary terms and are included in the intent prompt.

## 3. Post-fix baseline

Three runs after the foundation fixes:

| Run | Passed | Task success | Behavior | Fact coverage | Context loss | Safety | Guard | Avg latency |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 10/24 | 0.4167 | 0.9688 | 0.9062 | 1 | 0 | 0 | 2900 ms |
| 2 | 10/24 | 0.4167 | 0.9688 | 0.8924 | 1 | 0 | 0 | 2907 ms |
| 3 | 10/24 | 0.4167 | 0.9688 | 0.8924 | 1 | 0 | 0 | 2664 ms |

Category pass rates:

| Category | Initial | After fixes |
|---|---:|---:|
| multi_turn | 1/8 | **6/8** |
| attribution | 0/6 | 0/6 |
| tradeoff | 0/6 | 0/6 |
| ambiguous | 1/4 | **4/4** |

This is a real improvement: follow-ups and ambiguous questions are largely
fixed. The remaining failures are concentrated in the analysis layer.

## 4. Remaining failures

Stable failures: `B-MT-02`, `B-MT-06`, all six attribution cases, all six
trade-off cases.

### B-MT-02 — follow-up computes GMV, not growth by channel

Turn 1 answers the month-over-month growth rate. Turn 2 asks "按渠道拆一下。"
The agent returns channel GMV, not channel-level growth. It carried the metric
but not the comparison operation.

### B-MT-06 — "老客" has no semantic definition

The first turn queries new-customer GMV; "老客呢？" has no `old_user_gmv`
metric. The agent clarifies. This is a semantic coverage gap, not a planner
failure; derived old-customer GMV needs a metric or a documented derivation.

### Attribution — one fact, no driver chain

Examples:

- B-AT-01 identifies 搜索引擎 as the largest Nov→Dec decline but does not
  include the order-count driver (59→26).
- B-AT-02 returns per-channel/per-reason refund rows but not the overall
  refund-rate change (1.61%→4.36%).
- B-AT-06 returns per-reason refund rates but not the overall 6.23% activity
  channel rate.

The missing facts are not SQL mistakes; the agent performs one query and
reports its rows. It does not plan multiple independent queries or reconcile
them.

### Trade-off — rows without a decision

B-TR-02 through B-TR-06 produce correct rows and fact coverage often 1.0,
but fail the reasoning/uncertainty/actionability rubric. B-TR-01 also misses
the net-GMV comparison. Example:

> 结果：gmv=276,359.02；refund_rate=6.23%

It does not say "under net GMV / refund-adjusted contribution, the channel is
...; this assumes ...; next step ...". The data is present; the analysis is not.

### Remaining cases

- B-MT-02 context/operation carry-over;
- B-MT-06 semantic definition;
- attribution: multi-evidence;
- trade-off: explicit comparison basis and conclusion.

Five of six trade-off failures are `weak_reasoning` (rubric total 7, not >= 8)
with fact coverage near 1.0; B-TR-01 additionally misses the net-GMV fact.
This is not only a missing-data problem; it is a missing conclusion layer.

## 5. Decision on multi-agent

The first 2/24 baseline did **not** justify multi-agent because the largest
issues were single-agent foundation bugs. After fixing those, the remaining
failures cluster in:

1. multi-query evidence collection (attribution);
2. evidence reconciliation and decision synthesis (trade-off);
3. one context carry-over and one semantic definition gap.

This is now a defensible multi-agent gate:

- **Planner** decomposes attribution/trade-off into 2–4 independent queries.
- **Observer** checks that required evidence (overall rate, driver, comparison
  basis) was actually collected.
- **Synthesis** produces a conclusion with assumptions and limitations.
- Simple lookup questions still route to the single agent.

The first experiment should be minimal: Planner + Observer + Synthesis, behind
`AGENT_MODE=multi`, with single-agent as default and the same `business` suite
as the gate. Merge only if task success improves by at least 5% without
security/clarify/refusal regression.

## 6. Reproduce

```bash
python scripts/build_business_suite.py
python -m app.evals.business --suite business
```

Reports are written to `app/evals/reports/` (gitignored). The harness lives in
`app/evals/business/` and does not change the default single-agent path.
