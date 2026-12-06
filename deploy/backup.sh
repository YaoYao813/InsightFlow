#!/usr/bin/env bash
# Backup managed PostgreSQL + local DuckDB/Chroma volume.
set -euo pipefail
cd "$(dirname "$0")"

if [[ ! -f .env.prod ]]; then
  echo "missing deploy/.env.prod" >&2
  exit 1
fi

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p backups
PG_URL="$(grep '^DATABASE_URL=' .env.prod | cut -d= -f2- | sed 's/+asyncpg//')"

echo "==> postgres dump"
docker run --rm -e PGURL="$PG_URL" postgres:16-alpine \
  sh -c 'pg_dump "$PGURL"' > "backups/postgres-${STAMP}.sql"

echo "==> analytics/vector volume"
tar -C .. -czf "backups/data-${STAMP}.tar.gz" data

echo "backups written to deploy/backups/"
