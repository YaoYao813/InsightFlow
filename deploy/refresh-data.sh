#!/usr/bin/env bash
# Refresh semantic definitions, DuckDB snapshot and vector index without
# re-running migrations or changing the admin password.
set -euo pipefail
cd "$(dirname "$0")"
COMPOSE=(docker compose -f docker-compose.prod.yml --env-file .env.prod)

"${COMPOSE[@]}" --profile init run --rm --entrypoint sh init -c '
  python -m app.semantic.loader --validate --sync &&
  python -m app.data.build_warehouse &&
  python -m app.rag.ingest
'
