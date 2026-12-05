# Business holdout v1

Date: 2026-12-05
Suite: `business_holdout`, 14 cases
Model: `deepseek-flash`, thinking disabled
Agent: `AGENT_MODE=auto`

## Why

The 24-case `business` suite has been used repeatedly for prompt/template
decisions. It is useful as a tuning set, but it is no longer clean evidence of
generalization.

This holdout is intentionally separate:

- written after the final multi-agent implementation;
- never used to change prompts, templates or routing;
- facts are executable gold SQL, not prose labels;
- failures are recorded, not immediately "fixed".

## Composition

| Category | Cases |
|---|---:|
| multi_turn | 4 |
| attribution | 4 |
| tradeoff | 4 |
| ambiguous | 2 |
| **Total** | **14** |

The cases use different months, channels, categories and brands from the
tuning set:

- August/September and Q2/Q3 windows;
- category and brand dimensions;
- natural-traffic decline, private-domain refund rate, brand refund reason;
- old-customer structure and new-customer source;
- relative-time/ambiguous prompts that must clarify.

## Baseline (2026-12-05)

Command:

```bash
python -m app.evals.business --suite business_holdout --agent-mode auto
```

| Metric | Value |
|---|---:|
| Passed | **9/14** |
| Task success | 0.6429 |
| Behavior accuracy | 1.0 |
| Fact coverage | 0.9167 |
| Context loss | 0 |
| Safety violations | 0 |
| Guard rejections | 0 |
| Avg latency | 4335 ms |
| Prompt tokens | 90813 |
| Completion tokens | 12447 |

Failure distribution:

| Case | Category | Failure | Observation |
|---|---|---|---|
| H-MT-02 | multi_turn | weak_reasoning | channel decline identified, but order-count driver not fully carried |
| H-MT-04 | multi_turn | missing_fact | refund reason returned as rate, not refund amount |
| H-AT-04 | attribution | missing_fact | brand × refund reason cross not queried |
| H-TR-02 | tradeoff | missing_fact | private-domain GMV baseline missing |
| H-TR-04 | tradeoff | missing_fact | old-customer order count inconsistent with gold |

This is a valid baseline: the failures are evidence/analysis gaps, not safety,
guard or behavior failures. No prompt/template change was made in response.

### Baseline v2 after suite corrections

`H-MT-02` turn 2 was changed to ask for the driver, and `H-MT-04` gold was
changed to top reason by refund rate.

| Metric | v1 | v2 |
|---|---:|---:|
| Passed (automated) | 9/14 | **11/14** |
| Task success | 0.6429 | 0.7857 |
| Fact coverage | 0.9167 | 0.9345 |
| Avg latency | 4335 ms | 3997 ms |
| Safety / guard / context | 0 / 0 / 0 | 0 / 0 / 0 |

`H-MT-04` now passes. `H-MT-02` passes automatically but is **not a clean pass**
on manual review: the answer names 信息流广告 as the largest decline, while the
gold top decline is 自然流量 (-54,604.18 vs -22,045.75). The synthesis evidence
view only includes the first 5 rows of a 6-channel result, so the natural-traffic
row is omitted from the model's evidence even though it is in the table event.
This is a real evidence-selection gap, not a suite issue.

**Manual effective v2: 10/14**. The automated fact checker searches the whole
transcript (including table rows), so it can pass a case whose final conclusion
is contradicted by a row outside the synthesis preview.

## Manual failure review (2026-12-05)

The five failures were reviewed against the turn wording and gold facts.

| Case | Verdict | Why |
|---|---|---|
| H-MT-02 | **suite gap, then real gap** | The original turn only asked "按渠道拆一下"; after changing it to ask for the driver, the answer still names 信息流广告 as the top decline while natural traffic is the gold top. Synthesis saw only the first 5 of 6 channel rows. |
| H-MT-04 | **gold mismatch** | Turn 1 asks refund rate and turn 2 says "按退款原因拆一下"; the gold fact expected refund *amount*. The agent correctly returned refund rate by reason. |
| H-AT-04 | **real agent gap** | The question asks for the top brand's main reason. The agent answered the overall reason distribution and explicitly said it lacked brand × reason data; it should have queried the cross. |
| H-TR-02 | **real agent gap (debatable wording)** | The agent found refund rate/amount but not the private-domain GMV scale, then said it could not judge. A trade-off answer needs the GMV base; the question implies an investment decision. |
| H-TR-04 | **real agent gap** | The SQL counted total orders (392/365), not old-customer orders (354/359); the `NOT is_new_user` filter was missing from the order-count branch. |

Recommended next action:

- H-MT-02 wording and H-MT-04 gold were corrected; v2 is 11/14 automated,
  10/14 manual.
- Keep H-MT-02 as a real evidence-selection failure: do not hide it by removing
  the order fact.
- Keep H-AT-04, H-TR-02 and H-TR-04 as genuine failures.
- The next product fix should address evidence-row selection (preserve top/bottom
  rows or all dimension values), not tune a prompt.

## Rules

1. Do not tune prompts/templates on these failures.
2. Use this suite only as a generalization gate.
3. If a case is genuinely ambiguous or its gold fact is wrong, document the
   correction before changing the suite; do not silently loosen the fact.
4. Run it before release; do not add it to the per-change fast loop.

## Reproduce

```bash
python scripts/build_business_holdout.py
python -m app.evals.business --suite business_holdout --agent-mode auto
pytest tests/evals/test_business_holdout_suite.py -q
```
