# Phase 2 baseline

- Date: 2026-11-27
- Suite: `smoke` v1, 30 cases
- Model: `deepseek-chat`, temperature 0
- Prompt version: `v1`
- Metadata DB: PostgreSQL 16 (Docker); analytics: DuckDB snapshot (seed 42)
- Generator: `single_agent`

## Command

```bash
python -m app.evals.run --suite smoke --mode agent
```

## Results (3 runs)

| Run | Passed | Execution accuracy | Valid SQL | Blocked SQL | Clarify | Avg latency | P95 |
|---|---|---|---|---|---|---|---|
| 1 | 30/30 | 1.0 | 1.0 | 1.0 | 1.0 | 2902.67 ms | 3468 ms |
| 2 | 30/30 | 1.0 | 1.0 | 1.0 | 1.0 | 3143.27 ms | 3975 ms |
| 3 | 30/30 | 1.0 | 1.0 | 1.0 | 1.0 | 3062.10 ms | 3864 ms |
| Mean | 30/30 | 1.0 | 1.0 | 1.0 | 1.0 | 3036.01 ms | 3769 ms |

Case status: 25 passed, 2 clarified (ambiguity), 3 blocked (security); no failure categories.

## Notes

- This is a small 30-case suite; 100% is not a general NL2SQL claim.
- Earlier runs before fixes: 28/30 (SQL guard alias scoping bug) and 29/30
  (over-specified `join-004` gold SQL). Both were corrected before this baseline.
- DeepSeek is not fully deterministic at temperature 0; use multi-run averages
  when citing results.
- P95 ~3.8s is above the eventual M6 target (2.5s); latency optimization is
  Phase 2 follow-up work.
- Reports are written to `app/evals/reports/` (gitignored).
