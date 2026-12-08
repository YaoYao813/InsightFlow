#!/usr/bin/env bash
# Single-VM deploy/update: build, migrate/bootstrap, start services.
set -euo pipefail
cd "$(dirname "$0")"

if [[ ! -f .env.prod ]]; then
  echo "missing deploy/.env.prod (copy .env.prod.example first)" >&2
  exit 1
fi

FILES=(-f docker-compose.prod.yml)
obs="${OBSERVABILITY:-}"
if [[ -z "$obs" ]]; then
  obs="$(sed -n 's/^OBSERVABILITY=//p' .env.prod | tail -n 1)"
fi
if [[ "$obs" == "1" ]]; then
  FILES+=(-f docker-compose.observability.yml)
fi
COMPOSE=(docker compose "${FILES[@]}" --env-file .env.prod)

echo "==> build api image"
"${COMPOSE[@]}" build api

echo "==> migrate and refresh data (one-shot)"
"${COMPOSE[@]}" --profile init run --rm init

echo "==> start services"
"${COMPOSE[@]}" up -d --remove-orphans

echo "==> status"
"${COMPOSE[@]}" ps
