#!/usr/bin/env bash
# Single-VM deploy/update: build, migrate/bootstrap, start services.
set -euo pipefail
cd "$(dirname "$0")"

if [[ ! -f .env.prod ]]; then
  echo "missing deploy/.env.prod (copy .env.prod.example first)" >&2
  exit 1
fi

COMPOSE=(docker compose -f docker-compose.prod.yml --env-file .env.prod)

echo "==> build api image"
"${COMPOSE[@]}" build api

echo "==> migrate and refresh data (one-shot)"
"${COMPOSE[@]}" --profile init run --rm init

echo "==> start services"
"${COMPOSE[@]}" up -d --remove-orphans

echo "==> status"
"${COMPOSE[@]}" ps
