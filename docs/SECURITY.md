# Authentication, RBAC, RLS and masking

## Authentication

- `POST /api/v1/auth/login` verifies a PBKDF2-HMAC-SHA256 password hash and
  issues an HS256 JWT.
- Roles/scopes are reloaded from PostgreSQL on every request; JWT claims are
  not trusted for authorization.
- `/chat` requires `chat:ask`, `/metrics` requires `metric:read`, audit endpoints
  require `audit:read`. Admin wildcard scope is `admin:*`.

## RBAC and data sources

- Metric list/detail filter by `metric_definition.access_roles` intersected with
  the caller's roles. Admin sees all.
- Agent context and `metric_lookup` use the same role filtering.
- Tool scopes are enforced by `ToolRegistry` (`sql_execute` is internal, not an
  HTTP endpoint).
- `role_data_source` grants data sources explicitly; a role without a grant
  cannot pass that data source to `/chat`. Admin sees all active sources in the
  demo; other roles see only granted sources.

## Default-deny policy coverage

Role flags (Alembic `0002_security_hardening`):

| flag | meaning |
|---|---|
| `enforce_rls` | every queried table must have an enabled RLS policy |
| `enforce_masking` | every selected PII column must have a mask policy |
| `bypass_rls` / `bypass_masking` | explicit bypass; ignored when an enforce flag is set |

- `enforce_*` wins over `bypass_*` (deny-overrides). A user with both `admin`
  and `operations` is still restricted by operations policies.
- Missing table coverage or an unmasked PII column raises a permission error
  before execution and is written to `query_audit` as `blocked`.
- Coverage is checked offline and in CI:

  ```bash
  python -m app.db.security_check
  ```

  It compares the semantic whitelist with `rls_policy`, validates every policy
  expression, and checks `column_catalog.is_pii` against mask policies.

## RLS

- `rls_policy` rows are loaded per role + data source.
- `app/sql/rls.py` wraps every matching physical table reference:
  `(SELECT * FROM t WHERE <policy>) AS alias`, including tables inside CTEs and
  subqueries, so those cannot bypass row filters.
- Demo policy: `operations` only sees channels 1–3 on `fact_order`,
  `fact_order_item`, `fact_refund` and `dim_channel`; the other whitelisted
  tables have explicit `1=1` allow policies.
- Demo admin has `bypass_rls=true`; finance/analyst/viewer do not enforce RLS.
- Multiple roles AND their RLS filters (most restrictive).

## Column masking

- `column_mask_policy` rows are resolved to `table.column` via the catalog.
- `app/sql/masking.py` rewrites SELECT projections before execution:
  `full`, `partial` (prefix/suffix/stars) and `hash` (SHA-256 prefix) modes.
- `SELECT *` over a table with mask/PII rules fails closed; list columns explicitly.
- Multiple mask rules for the same column use `full > hash > partial`.
- Demo policy: `operations` sees partially masked `dim_user.email_masked` and
  `phone_masked` after re-running `python -m app.db.init --seed-only` once the
  semantic catalog has been synced.
- Audit preview stores the masked SQL/result, not plaintext.

## Rate limiting

- `/chat` uses a fixed-window limiter keyed by user; default 10/min.
- Redis is used when `REDIS_URL` is set; otherwise an in-process limiter is used.
- Exceeding the limit returns `429`, code `1005`, and `Retry-After`.
- Redis outages fail open for availability (logged); permission decisions never
  fail open.

## Multi-agent security regression

`tests/security/test_multi_agent_security.py` runs the real multi-agent runner
with a fake LLM but real tools, executor, policy repository and audit table:

- operations role under parallel sub-queries sees only channels 1–3;
- `dim_user.email_masked` stays partially masked in sub-query results;
- two allowed sub-queries produce two `query_audit` rows;
- Planner write steps are dropped before execution;
- a guard-rejected SQL attempt is audited as `blocked`, then the repaired SQL is
  audited as `allowed`;
- role-gated glossary terms (e.g. finance-only 退款率 for operations) are omitted
  from the context and Planner prompt.

## PostgreSQL CI

- `.github/workflows/ci.yml` runs the full SQLite suite plus a PostgreSQL 16
  service job: `alembic upgrade head` then `pytest -m postgres`.
- `tests/integration/test_postgres_security.py` verifies role grants, RLS,
  masking and coverage against real PostgreSQL.

## Known limits

- Policy expressions must be a single boolean expression; unqualified columns
  are recommended inside policies.
- Coverage assumes the same table names across data sources; multi-schema source
  onboarding needs a per-source whitelist.
- Alias resolution is scope-aware only for tables known to the whitelist; an
  ambiguous alias may skip column-level checks (tables still whitelisted).
- Coverage must be re-run after adding tables/columns to the semantic layer.
- Memory/eval/multi-source RB cases (parts of RB-01–RB-14) remain out of scope
  until those features exist.
- Tests: `tests/security/test_sql_governance.py`,
  `tests/security/test_tool_access.py`, `tests/security/test_rls_masking.py`,
  `tests/security/test_multi_agent_security.py`,
  `tests/integration/test_security_check.py`,
  `tests/integration/test_data_source_rbac.py`,
  `tests/integration/test_auth.py`, `tests/integration/test_audit_api.py`.
