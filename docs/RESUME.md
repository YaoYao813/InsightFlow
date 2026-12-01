# Resume material

All numbers below come from the fixed 80-case suite and the repository
documentation; see [EVAL_REPORT.md](EVAL_REPORT.md) and [LATENCY.md](LATENCY.md).

## Three bullets

- Built a read-only enterprise analytics platform (FastAPI, PostgreSQL, DuckDB,
  LangGraph, Chroma) that turns natural-language questions into governed SQL,
  results, charts and auditable conclusions.
- Implemented a deterministic SQL governance layer (SQLGlot AST, single
  SELECT/WITH, table/column allowlists, auto LIMIT, timeout) plus RBAC, RLS and
  column masking; every query and block is written to `query_audit`.
- Reached **80/80** on a fixed 80-case evaluation (execution accuracy, valid SQL,
  security, clarification and refusal all 1.0) and reduced P95 latency from
  **8.6 s to ~2.4 s** by reusing the LLM HTTP connection and trimming unused
  output.

## Interview questions

**Why a single agent instead of multi-agent?**
The single agent passes the fixed 80-case suite; there is no stable failure set
that justifies a Planner/Reviewer/Synthesis layer. The project rule is
failure-driven: multi-agent work starts only when a hard suite shows a repeatable
single-agent gap of at least the agreed margin.

**How do you guarantee read-only?**
Three layers: the data source must be `is_read_only`; every SQL statement goes
through `SqlGuard` (AST root, single statement, allowlists, LIMIT, timeout); the
DuckDB connection is opened read-only. Agents never touch the database directly;
they call tools, and tools use `ReadOnlyExecutor`.

**How is permission enforced?**
RBAC checks scopes at the API, RLS policies are injected into the AST before
execution, and column masks rewrite the SELECT list. Missing policy is
default-deny for roles with `enforce_rls`/`enforce_masking`; the admin bypass is
an explicit flag. Security tests cover CTE/subquery bypass attempts.

**How do you evaluate it?**
A fixed suite of 80 cases: gold SQL is executed against a seeded DuckDB snapshot;
agent output is compared with numeric tolerance. Categories cover aggregation,
ranking, time series, joins, metric semantics, ambiguity, security and
out-of-scope refusal. Reports include stage timings and token counts. The first
version passed 64/80; the failure history and fixes are documented rather than
hidden.

**Why did latency drop?**
Baseline: two sequential LLM calls, each creating a new HTTP client. Phase 0
measured TTFT and connection time; Phase 1 reused one keep-alive client, removed
an unused `explanation` field and capped output. The same suite went from
6.4 s avg / 8.6 s P95 to 1.7-1.8 s avg / 2.37-2.39 s P95, still 80/80. The
remaining time is two LLM calls; the first call in a fresh process can still be
slow.

**What would you do next?**
Cold-start warm-up, a deterministic intent fast path or a faster model only if
the target tightens; otherwise Phase 6 demo/UI polish. Do not add multi-agent
without a failing hard suite.

## Honest limitations

- 80/80 is not general NL2SQL accuracy.
- DeepSeek is nondeterministic at temperature 0.
- The suite's security cases assert safe behavior, not that every dangerous
  string reaches the guard.
- The UI is a demo, not a production console (no token streaming, no frontend
  build, table capped at 100 rows client-side).
