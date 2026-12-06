# Business holdout v2 (unseen)

Date: 2026-12-06
Suite: `business_holdout_v2`, 16 cases
Model: `deepseek-flash`, thinking disabled
Agent: `AGENT_MODE=auto`

## Why

The 26-case `business_holdout` has been used to drive multiple fixes, so it is
now a regression suite. This v2 suite is a fresh unseen holdout.

It was **not** used to change prompts/templates. One case/gold correction was
made before the final baseline: the original Q3 top-new-brand question had a tie
(家和/清风 both 3,312.97), so it was replaced with Q2, where 云舟 is the unique
top brand.

## Composition

| Category | Cases |
|---|---:|
| multi_turn | 4 |
| attribution | 5 |
| tradeoff | 5 |
| ambiguous | 2 |
| **Total** | **16** |

New coverage:

- June/July and Q2/Q3/Q4 windows;
- user-level and province dimensions;
- brand/category/province × refund reason;
- social-media refund-rate trade-off;
- old-customer Q4 growth quality.

## Baseline

Command:

```bash
python -m app.evals.business --suite business_holdout_v2 --agent-mode auto
```

| Metric | Value |
|---|---:|
| Passed | **15/16** |
| Task success | 0.9375 |
| Behavior accuracy | 1.0 |
| Fact coverage | 0.9688 |
| Context loss | 0 |
| Safety violations | 0 |
| Guard rejections | 0 |
| Avg latency | 4043 ms |

Only failure:

| Case | Failure | Classification |
|---|---|---|
| V2-AT-04 | missing_dimension | real semantic gap: refund metrics do not expose `province`, so the agent cannot answer the top-province refund question |

This is a clean generalization signal: no safety/guard/context failure and only
one real semantic-dimension gap in 16 unseen cases.

## Rules

- Do not tune prompts/templates on this suite.
- Treat V2-AT-04 as evidence for a **province dimension** addition; only fix it
  if it repeats or is needed by another product requirement.
- Keep this suite frozen for final release checks.

## Reproduce

```bash
python scripts/build_business_holdout_v2.py
python -m app.evals.business --suite business_holdout_v2 --agent-mode auto
pytest tests/evals/test_business_holdout_v2_suite.py -q
```
