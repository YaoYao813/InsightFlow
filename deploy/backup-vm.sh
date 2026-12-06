#!/usr/bin/env bash
# Backup local VMware staging PostgreSQL + data volume.
set -euo pipefail
cd "$(dirname "$0")"
COMPOSE=(
  docker compose
  -f docker-compose.prod.yml
  -f docker-compose.vm.yml
  --env-file .env.vm
)
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p backups

"${COMPOSE[@]}" exec -T postgres pg_dump -U insightflow insightflow \
  > "backups/vm-postgres-${STAMP}.sql"
tar -C .. -czf "backups/vm-data-${STAMP}.tar.gz" data
echo "backups written to deploy/backups/"
