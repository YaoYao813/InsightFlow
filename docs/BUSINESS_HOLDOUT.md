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
