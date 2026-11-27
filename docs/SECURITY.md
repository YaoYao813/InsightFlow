# Authentication, RBAC, RLS and masking

## Authentication

- `POST /api/v1/auth/login` verifies a PBKDF2-HMAC-SHA256 password hash and
  issues an HS256 JWT.
- Roles/scopes are reloaded from PostgreSQL on every request; JWT claims are
  not trusted for authorization.
- `/chat` requires `chat:ask`, `/metrics` requires `metric:read`, audit endpoints
  require `audit:read`. Admin wildcard scope is `admin:*`.

## RBAC

- Metric list/detail filter by `metric_definition.access_roles` intersected with
  the caller's roles. Admin sees all.
- Agent context and `metric_lookup` use the same role filtering.
- Tool scopes are enforced by `ToolRegistry` (`sql_execute` is internal, not an
  HTTP endpoint).

## RLS

- `rls_policy` rows are loaded per role + data source.
- `app/sql/rls.py` wraps every matching physical table reference:
  `(SELECT * FROM t WHERE <policy>) AS alias`, including tables inside CTEs and
  subqueries, so those cannot bypass row filters.
- Demo policy: `operations` only sees channels 1–3 on `fact_order`,
  `fact_order_item`, `fact_refund` and `dim_channel`.
- Admin bypasses RLS; finance has no demo RLS policy.

## Column masking

- `column_mask_policy` rows are resolved to `table.column` via the catalog.
- `app/sql/masking.py` rewrites SELECT projections before execution:
  `full`, `partial` (prefix/suffix/stars) and `hash` (SHA-256 prefix) modes.
- `SELECT *` over a table with mask rules fails closed; list columns explicitly.
- Demo policy: `operations` sees partially masked `dim_user.email_masked` and
  `phone_masked` after re-running `python -m app.db.init --seed-only` once the
  semantic catalog has been synced.
- Audit preview stores the masked SQL/result, not plaintext.

## Known limits

- Policy expressions must be a single boolean expression; unqualified columns
  are recommended inside policies.
- Alias resolution is scope-aware only for tables known to the whitelist; an
  ambiguous alias may skip column-level checks (tables still whitelisted).
- Data-source-level role grants, rate limiting and full RB-01–RB-14 coverage are
  still follow-up work.
- Tests: `tests/security/test_sql_governance.py`,
  `tests/security/test_tool_access.py`, `tests/security/test_rls_masking.py`,
  `tests/integration/test_auth.py`, `tests/integration/test_audit_api.py`.
