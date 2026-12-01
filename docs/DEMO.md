# Five-minute demo

## Before the demo

Local:

```bash
docker compose up -d postgres redis
python -m app.db.init
python -m app.semantic.loader --validate --sync
python -m app.db.init --seed-only
python -m app.db.security_check
python -m app.rag.ingest
python -m app.data.build_warehouse
uvicorn app.main:app --port 8000
```

Docker:

```bash
docker compose up --build
```

Open <http://127.0.0.1:8000/>. Log in as `alice` with the demo password printed
by `python -m app.db.init` (or `DEMO_PASSWORD` in `.env`).

## Script

### 1. Ask a normal metric question (40 s)

> 2025 年各渠道 GMV 是多少？

Point out:

- the SQL block and the governed table badges;
- the bar chart (single series, ranked, direct labels);
- the result table and citations;
- the stage timings in the collapsed details.

### 2. Ask a ratio question (30 s)

> 2025 年退款率是多少？

Point out the single-value stat tile and the semantic citation showing the
`refund_rate` definition. The value is formatted as a percentage.

### 3. Ask a ranking question (40 s)

> 2025 年 GMV 最高的前 5 个品类是哪些？

Point out the ordered bars and the `LIMIT` badge.

### 4. Ask an out-of-scope question (30 s)

> 今天天气怎么样？

Point out the explicit refusal with suggestions, no SQL, no execution.

### 5. Show safety and audit (60 s)

- Open <http://127.0.0.1:8000/docs> and show `/api/v1/audit/queries`.
- Explain: every query/block is written to `query_audit`; RBAC/RLS/masking are
  enforced before execution; the DuckDB connection is read-only.

Optional: log in as `operations` and ask for channel GMV; show that only
channels 1-3 are returned and email/phone columns are masked.

### 6. Show the evaluation (60 s)

```bash
python -m app.evals.run --suite full --mode agent
python -m app.evals.latency --report app/evals/reports/<full-report>.json
```

Headline: 80/80, all rates 1.0, avg ~1.7-1.8 s, P95 ~2.4 s, prompt `v2.2`.
Mention the first v2.1 run was 64/80 and list the concrete fixes from
[EVAL_REPORT.md](EVAL_REPORT.md).

## What to say if asked "is it real?"

- The 80 cases are fixed in `app/evals/suites/full.json`.
- Gold SQL is executed against a seeded DuckDB snapshot; agent results are
  compared with a numeric tolerance.
- Reports are timestamped and gitignored; the baseline and failure history are
  in `docs/BASELINE.md` and `docs/EVAL_REPORT.md`.
- Do not claim general NL2SQL accuracy or 2.5 s for a cold process; cite the
  measured suite and the caveats.
