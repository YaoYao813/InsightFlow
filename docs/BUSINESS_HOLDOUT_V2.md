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

## Post-baseline semantic change (2026-12-07)

`province` and `region` were added to `refund_amount`, `refund_order_count` and
`refund_rate`; `new_user_aov` and `old_user_aov` were added. V2-AT-04 was rerun
alone as a targeted check (not used to tune prompts).

The first targeted run still failed: the agent found 广东省 as the top refund
province, but queried refund reasons only globally. That was a deterministic
follow-up gap, not a missing semantic dimension.

A deterministic observer follow-up was then added: when a refund question asks
for a reason and a completed result contains a top brand/category/user-level/
province/region but no `refund_reason` column, the observer asks the same
question for that top value only. The follow-up prefers amount/GMV/count
measures over rates and is skipped when the result already has a reason split.

Targeted recheck after the follow-up:

| Metric | Value |
|---|---:|
| Passed | **1/1** |
| Fact coverage | 1.0 |
| Queries | 4 |
| Avg latency | 5611 ms |
| Safety / guard | 0 / 0 |

The suite remains frozen; only this one case was rerun. The full 16-case suite
was not re-run and the baseline table above remains the historical baseline.

## Release rerun (2026-12-08)

On commit `716da82` (VM, Chroma + FastEmbed, `AGENT_MODE=auto`) the full v2
suite passed **16/16** with task success 1.0, behavior 1.0, fact coverage 1.0,
no context loss, safety violations or guard rejections, and avg latency
4850.38 ms. The baseline table above remains the historical pre-change baseline.

The next unseen holdout is documented in
[BUSINESS_HOLDOUT_V3.md](BUSINESS_HOLDOUT_V3.md).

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
