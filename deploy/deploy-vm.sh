#!/usr/bin/env bash
# Local VMware staging deploy: local PostgreSQL + HTTP Caddy.
set -euo pipefail
cd "$(dirname "$0")"

if [[ ! -f .env.vm ]]; then
  echo "missing deploy/.env.vm (copy .env.vm.example first)" >&2
  exit 1
fi

COMPOSE=(
  docker compose
  -f docker-compose.prod.yml
  -f docker-compose.vm.yml
  --env-file .env.vm
)

echo "==> build image"
"${COMPOSE[@]}" build api

echo "==> start postgres + redis"
"${COMPOSE[@]}" up -d --wait postgres redis

echo "==> migrate, bootstrap admin, refresh data"
"${COMPOSE[@]}" --profile init run --rm init

echo "==> start api + caddy"
"${COMPOSE[@]}" up -d --remove-orphans

echo "==> status"
"${COMPOSE[@]}" ps
