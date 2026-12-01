# Phase 6: Harness, UI, deployment and demo

Date: 2026-12-01

## Status

| ID | Deliverable | Status |
|---|---|---|
| T6.1 | 80-case eval suite | Done (`app/evals/suites/full.json`) |
| T6.2 | Regression report | Done (`docs/EVAL_REPORT.md`, `docs/BASELINE.md`) |
| T6.3 | Simple UI | Done (`app/static/`) |
| T6.4 | Docker Compose | Done: image built, API healthcheck healthy, UI + chat SSE verified |
| T6.5 | README / 5-minute demo | Done (`README.md`, `docs/DEMO.md`) |
| T6.6 | Resume material | Done (`docs/RESUME.md`) |

## UI

The UI is a dependency-free static app served by FastAPI:

- `GET /` serves `app/static/index.html`.
- `/static/*` serves CSS/JS.
- No Node build step, no CDN, no external font.
- Login uses `POST /api/v1/auth/login`; the JWT is kept in `sessionStorage`.
- Chat uses `fetch` streaming against `POST /api/v1/chat` (SSE over `ReadableStream`).
- Rendered events: `status`, `sql`, `table`, `citation`, `message`, `clarify`,
  `refusal`, `error`, `done`.
- The `sql` event includes `sql_pretty` (SQLGlot pretty print, display only);
  execution and audit still use the governed `sql`.
- The result table is always present. A chart is added when the result has one
  category/date column and one numeric measure:
  - one row -> stat tile;
  - time-like first column -> line chart;
  - otherwise -> ranked horizontal bars.
- Chart conventions: one validated blue series, 2px lines, 4px rounded bar ends,
  hairline grid, direct value labels, hover/focus tooltips, table view kept.
- Theme follows `prefers-color-scheme`; a toggle persists the choice.
- CSP, `nosniff`, `no-referrer` and `X-Frame-Options: DENY` are set for `/` and
  `/static/*`.
- Untrusted strings are written with `textContent`, never `innerHTML`.

### Run locally

```bash
uvicorn app.main:app --reload --port 8000
# UI:   http://127.0.0.1:8000/
# Docs: http://127.0.0.1:8000/docs
```

Demo login is `alice` with the password printed by `python -m app.db.init`
(or `DEMO_PASSWORD` from `.env`).

## Docker

```bash
docker compose up --build
```

The API container runs migrations, seeds roles/users/data sources, syncs the
semantic layer, checks security policy coverage, ingests RAG documents, builds
the DuckDB snapshot, then starts uvicorn. PostgreSQL and Redis have healthchecks;
the API has its own `/health` healthcheck.

Verified locally: `insightflow-api:latest` built successfully, Compose reported
the API healthy, `GET /` returned 200 and a chat request streamed
`status/sql/table/citation/message/done` over SSE. A fresh database was also
initialized through the container command: 5 roles/users, 9 RLS policies,
2 column masks, and `Security policy coverage OK`.

`JWT_SECRET` and `LLM_API_KEY` come from `.env`; do not commit them. The build
accepts `PIP_INDEX_URL` for a faster regional mirror:

```bash
PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple docker compose build
```

## Tests

- UI static tests: `tests/integration/test_ui.py`.
- Full suite: **190 passed, 2 skipped** (PostgreSQL-marked tests need
  `POSTGRES_TEST_URL`; they pass separately).
- Browser smoke: login, ask a question, verify SQL/table/chart/citations render.
- See `docs/EVAL_REPORT.md` for the 80-case agent regression.

## Known limits

- SSE streams status and final events, not token-by-token answer text.
- Tables render at most 100 rows in the UI (server limit still applies).
- Charts show the first numeric measure; other columns remain in the table.
- No frontend build pipeline; this is intentionally a small demo UI.
- Docker image includes Chroma/FastEmbed even when vectors are disabled.
- The Docker build resolves dependency ranges at build time (no lockfile yet),
  so image contents can drift; pin versions if reproducibility matters.

## Next

- Optional: add a screenshot/demo GIF to the README.
- Optional: warm up the LLM connection on startup to reduce the first-request
  cold path.
- Optional: resume bullets and interview notes (T6.6) with only measured numbers.
