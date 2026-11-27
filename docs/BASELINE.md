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

## Phase 3 permission regression

After adding RBAC, RLS, column masking and the audit API, the admin baseline still
passes 30/30 (execution/valid/blocked/clarify all 1.0). Measured latency in that
run was higher: avg 5441 ms, P95 6453 ms. A single-question profile showed
LLM calls took 4178 ms of 4379 ms total while `sql_execute` took 98 ms, so the
increase is provider latency rather than RLS/masking overhead.

Live permission checks:

- `operations` query `2025 年各渠道的 GMV` returned only channels 1–3
  (RLS applied; CTE/subquery variants covered by tests).
- `operations` masked `dim_user.email_masked` to `u****.com`; admin saw the
  original (already masked) value.
- RLS policies and column masks were seeded into PostgreSQL; the audit table
  recorded the effective, permission-scoped SQL.
