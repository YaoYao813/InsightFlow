#!/usr/bin/env bash
# Deploy a pre-built image (GHCR): pull, backup, migrate/init, start, health.
#
#   IMAGE=ghcr.io/yaoyao813/insightflow:v0.1.0 ./deploy-image.sh
#
# If /ready does not become healthy, the previous API image is restored.
set -euo pipefail
cd "$(dirname "$0")"

if [[ ! -f .env.prod ]]; then
  echo "missing deploy/.env.prod (copy .env.prod.example first)" >&2
  exit 1
fi
if [[ -z "${IMAGE:-}" ]]; then
  echo "IMAGE is required, e.g. ghcr.io/yaoyao813/insightflow:v0.1.0" >&2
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

previous_image_id=""
api_id="$("${COMPOSE[@]}" ps -q api 2>/dev/null || true)"
if [[ -n "$api_id" ]]; then
  previous_image_id="$(docker inspect --format '{{.Image}}' "$api_id" 2>/dev/null || true)"
fi

echo "==> backup before deploy"
./backup.sh

echo "==> pull ${IMAGE}"
"${COMPOSE[@]}" pull api

echo "==> pin IMAGE in .env.prod"
if grep -q '^IMAGE=' .env.prod; then
  sed -i "s|^IMAGE=.*|IMAGE=${IMAGE}|" .env.prod
else
  printf '\nIMAGE=%s\n' "$IMAGE" >> .env.prod
fi

echo "==> migrate, bootstrap and refresh data"
"${COMPOSE[@]}" --profile init run --rm init

echo "==> start services"
"${COMPOSE[@]}" up -d --remove-orphans

ready() {
  "${COMPOSE[@]}" exec -T api python -c \
    "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/ready', timeout=5).read()" \
    >/dev/null 2>&1
}

echo "==> wait for /ready"
for _ in $(seq 1 45); do
  if ready; then
    "${COMPOSE[@]}" ps
    echo "deploy ok: ${IMAGE}"
    exit 0
  fi
  sleep 2
done

echo "deploy health check failed" >&2
if [[ -n "$previous_image_id" ]]; then
  rollback_tag="insightflow:rollback-$(date -u +%Y%m%dT%H%M%SZ)"
  echo "==> rollback api to previous image ${previous_image_id}" >&2
  docker tag "$previous_image_id" "$rollback_tag"
  sed -i "s|^IMAGE=.*|IMAGE=${rollback_tag}|" .env.prod
  IMAGE="$rollback_tag" "${COMPOSE[@]}" up -d --no-deps api
  for _ in $(seq 1 30); do
    if ready; then
      echo "rolled back to ${rollback_tag}" >&2
      exit 1
    fi
    sleep 2
  done
  echo "rollback health check also failed; manual intervention required" >&2
fi
exit 1
