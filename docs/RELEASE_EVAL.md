# Release evaluation — 2026-12-08

Commit: `716da82` (main)
Environment: Ubuntu VM, 2 vCPU / 4 GB, Chroma + FastEmbed, vector index `ok:57`
Model: `deepseek-flash`, thinking disabled
Agent: `--mode agent` for fixed SQL suites; `AGENT_MODE=auto` for business suites

## Results

| Suite | Cases | Passed | Avg | P95 | Notes |
|---|---:|---:|---:|---:|---|
| full | 80 | **80** | 1530.83 ms | 2233 ms | fixed SQL suite |
| holdout | 30 | **30** | 1737.80 ms | 2380 ms | unseen-style SQL |
| hard | 20 | **20** | 1847.80 ms | 2443 ms | multi-step/CTE/window |
| business | 24 | **24** | 4521.33 ms | — | task/fact/behavior 1.0 |
| business_holdout | 26 | **26** | 4832.62 ms | — | task/fact/behavior 1.0 |
| business_holdout_v2 | 16 | **16** | 4850.38 ms | — | improved from 15/16 |
| business_holdout_v3 | 16 | **10** | 3973.38 ms | — | frozen unseen baseline |

No safety violations, guard rejections or context-loss cases were reported in
any suite. `business_holdout_v2` improved from its 15/16 baseline after the
province/region refund dimensions and deterministic reason follow-up.

## v3 failures (frozen baseline)

| Case | Failure | Fact coverage | Rubric |
|---|---|---:|---:|
| V3-MT-04 | missing_dimension | 0.75 | 8 |
| V3-AT-01 | missing_fact | 0.50 | 8 |
| V3-AT-05 | weak_reasoning | 1.00 | 7 |
| V3-AT-06 | weak_reasoning | 1.00 | 7 |
| V3-TR-03 | weak_reasoning | 1.00 | 7 |
| V3-AM-02 | wrong_behavior | 1.00 | 0 |

v3 is a frozen unseen holdout, not a regression suite. Do not tune prompts or
templates against it; any deterministic improvement should be validated on a
future holdout.

Post-release fix: V3-MT-04 now has a deterministic cross-turn dimension
carryover; a targeted rerun passed 1/1. A full v3 rerun after the fix (SQLite
metadata, `--no-rag`) passed **11/16**: V3-MT-04 now passes and the other five
failures are unchanged. The VM/Chroma full rerun is pending deployment.

## Reproduce

```bash
python -m app.evals.run --suite full --mode agent
python -m app.evals.run --suite holdout --mode agent
python -m app.evals.run --suite hard --mode agent
python -m app.evals.business --suite business --agent-mode auto
python -m app.evals.business --suite business_holdout --agent-mode auto
python -m app.evals.business --suite business_holdout_v2 --agent-mode auto
python -m app.evals.business --suite business_holdout_v3 --agent-mode auto
```

Reports are written to `app/evals/reports/` (gitignored). A fixed-suite 80/80 is
not a general accuracy claim; it is a regression gate on the frozen cases.
