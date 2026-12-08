# Production deployment baseline

Date: 2026-12-06
Decision: **single VM, single API replica, managed PostgreSQL, local Chroma volume**

## Why this shape

- Chroma is embedded and stored on disk, so one API replica is the safe default.
- DuckDB is a read-only snapshot; a single writer/build job owns it.
- Managed PostgreSQL removes backup/patch/HA work from the VM.
- Redis stays local for rate limiting; losing it only affects fixed-window
  counters, not permissions.
- Caddy provides automatic TLS and is the only public entrypoint.

```text
Internet
  -> Caddy (80/443, TLS)
  -> API (one replica, private :8000)
      -> managed PostgreSQL
      -> local Redis
      -> /app/data (DuckDB + Chroma + embedding cache)
      -> DeepSeek API
```

## Files

| File | Purpose |
|---|---|
| `deploy/docker-compose.prod.yml` | API + Redis + Caddy + one-shot init job |
| `deploy/Caddyfile` | TLS, security headers, blocks public `/internal/metrics` |
| `deploy/.env.prod.example` | production environment template |
| `deploy/deploy.sh` | build, migrate/bootstrap, start |
| `deploy/refresh-data.sh` | refresh semantic/warehouse/RAG without migrations |
| `deploy/backup.sh` | PostgreSQL dump + `data/` archive |
| `.github/workflows/ci.yml` | lint/test/PG security + image build |
| `.github/workflows/release.yml` | tag/manual image release to GHCR |

## First deploy

1. Provision an Ubuntu VM with Docker Engine + Compose.
2. Provision managed PostgreSQL; allow the VM IP.
3. Point a DNS record at the VM.
4. Clone the repository and create the environment file:

```bash
cd deploy
cp .env.prod.example .env.prod
chmod 600 .env.prod
# set DOMAIN, DATABASE_URL, LLM_API_KEY, JWT_SECRET, ADMIN_PASSWORD
```

5. Build, migrate/bootstrap, refresh data, start:

If the Docker build downloads slowly, set `PIP_INDEX_URL` in `.env.prod` to a
regional mirror. The compose build passes it as a Docker build arg.

```bash
./deploy.sh
```

The `init` job runs:

```text
alembic upgrade head
python -m app.semantic.loader --validate --sync
python -m app.db.bootstrap_admin
python -m app.db.security_check
python -m app.data.build_warehouse
python -m app.rag.ingest
```

Semantic sync must run before `bootstrap_admin`: it creates the table/column
catalogue, and `bootstrap_admin` only installs the operations column-mask
policies when those catalogue rows already exist. Reversing the order makes
`security_check` fail closed on a fresh database.

6. Check:

```bash
curl -fsS https://$DOMAIN/health
curl -fsS https://$DOMAIN/ready
docker compose -f docker-compose.prod.yml ps
```

`/ready` must be `200`; it checks PostgreSQL, DuckDB, Redis, vector and LLM
configuration.

## Local VMware staging

This is the fastest way to exercise the real deployment on a local VM. It uses
a local PostgreSQL container and HTTP-only Caddy; production still uses managed
PostgreSQL and TLS.

### 1. VM

- Ubuntu Server 24.04 LTS
- 2 vCPU, 4 GB RAM, 30 GB disk (more if you want a large vector index)
- VMware network: **Bridged** is simplest; the VM gets a LAN IP reachable from
  the host. With NAT, forward host port 80 to the VM.

### 2. Install Docker on the VM

```bash
sudo apt update
sudo apt install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg |   sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo $VERSION_CODENAME) stable" |   sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io   docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker "$USER"
newgrp docker
```

### 3. Code and config

```bash
git clone https://github.com/YaoYao813/InsightFlow.git
cd InsightFlow/deploy
cp .env.vm.example .env.vm
chmod 600 .env.vm
# set LLM_API_KEY, JWT_SECRET, ADMIN_PASSWORD
# PIP_INDEX_URL defaults to a Tsinghua mirror in .env.vm.example
# HF_ENDPOINT defaults to hf-mirror.com in .env.vm.example
```

### 4. Start

```bash
./deploy-vm.sh
```

The script builds the image, starts local PostgreSQL + Redis, runs migrations,
bootstraps the admin, refreshes semantic data/warehouse/RAG, then starts API and
Caddy.

### 5. Access

From the host browser:

```text
http://<VM-LAN-IP>/
```

Login with `ADMIN_USERNAME` / `ADMIN_PASSWORD` from `.env.vm`.

Check:

```bash
curl -fsS http://<VM-LAN-IP>/health
curl -fsS http://<VM-LAN-IP>/ready
```

If UFW is enabled:

```bash
sudo ufw allow 22/tcp
sudo ufw allow 80/tcp
```

### 6. Backup

```bash
cd deploy
./backup-vm.sh
```

### 7. Later move to production

Replace the VM overlay with the managed-PostgreSQL/TLS path:

- stop the VM stack;
- provision managed PostgreSQL;
- copy `.env.prod.example` to `.env.prod`;
- set `DATABASE_URL`, `DOMAIN`, secrets and `IMAGE`;
- run `./deploy.sh`.

For data migration, restore the VM PostgreSQL dump into the managed instance
and copy `data/` to the server before the first production start.

## Updating

```bash
git pull
cd deploy
./deploy.sh          # rebuild image, migrate, refresh data, restart
./backup.sh          # before risky migrations or data refreshes
```

If FastEmbed cannot reach huggingface.co, keep `HF_ENDPOINT=https://hf-mirror.com`
in `.env.vm` (or the production equivalent). The model is cached under
`data/fastembed_cache` after the first successful ingest.

For data-only refresh:

```bash
./refresh-data.sh
```

## Observability

### Endpoints

| Endpoint | Use |
|---|---|
| `/health` | process liveness |
| `/ready` | dependency readiness (503 when not ready) |
| `/internal/metrics` | Prometheus exposition; private network only |

Caddy returns 404 for `/internal/metrics` on the public hostname. Scrape it from
the private Docker network, e.g. `api:8000/internal/metrics`.

With `APP_ENV=production`, `/docs`, `/redoc` and `/openapi.json` are disabled.
`/ready` reports the vector index as `disabled`, `empty`, `ok:<count>`, or
`error: ...`; vector state is informational and does not flip readiness.

### Metrics

- HTTP requests/latency by route/status;
- agent runs by status and route (single/multi);
- agent end-to-end latency;
- prompt/completion tokens and LLM calls;
- plan source: template/llm/fallback;
- sub-question count;
- guard rejections.

### Logs

The application writes structured JSON logs with `request_id` and
`agent_run_id`. Ship them to your log platform; do not log prompts or PII.

### Prometheus + Grafana stack

Optional overlay files:

| File | Purpose |
|---|---|
| `deploy/docker-compose.observability.yml` | Prometheus, Grafana, node-exporter, blackbox-exporter |
| `deploy/observability/prometheus/prometheus.yml` | scrape jobs for API, `/ready`, node and self |
| `deploy/observability/prometheus/alerts.yml` | availability, 5xx, latency, agent/LLM, guard, token and disk alerts |
| `deploy/observability/blackbox/blackbox.yml` | HTTP probe module |
| `deploy/observability/alertmanager/alertmanager.yml` | alert routing (default receiver is intentionally empty) |
| `deploy/observability/grafana/...` | datasource, dashboard provider and `InsightFlow Overview` |

Set `OBSERVABILITY=1` in `.env.prod` to make `deploy.sh` and `deploy-image.sh`
include the overlay (so `--remove-orphans` keeps the monitoring containers).
`GRAFANA_ADMIN_PASSWORD` is required when the overlay is enabled.

Start manually:

```bash
cd deploy
docker compose -f docker-compose.prod.yml -f docker-compose.observability.yml \
  --env-file .env.prod up -d
```

Prometheus and Grafana bind to `127.0.0.1` only. Reach them through an SSH
tunnel:

```bash
ssh -L 3000:127.0.0.1:3000 -L 9090:127.0.0.1:9090 -L 9093:127.0.0.1:9093 user@vm
# Grafana: http://127.0.0.1:3000
# Prometheus: http://127.0.0.1:9090
# Alertmanager: http://127.0.0.1:9093
```

Prometheus evaluates the alert rules and forwards firing alerts to
Alertmanager. The default receiver in `alertmanager.yml` is empty on purpose;
add a webhook, email or Slack receiver before relying on paging.

Implemented alerts:

- `InsightFlowApiDown` — scrape failing for 2 minutes;
- `InsightFlowReadyFailing` — `/ready` probe failing (covers PostgreSQL, DuckDB, Redis);
- `InsightFlowHigh5xxRate` — 5xx ratio > 2% for 5 minutes;
- `InsightFlowP95LatencyHigh` — HTTP P95 > 5 s for 5 minutes;
- `InsightFlowAgentErrorRateHigh` — agent `error` status > 10% for 10 minutes;
- `InsightFlowLlmErrors` — > 3 LLM client errors in 10 minutes;
- `InsightFlowGuardRejectionSpike` — > 5 guard rejections in 10 minutes;
- `InsightFlowDailyTokenBudget` — > 2,000,000 tokens in 24 hours (tune in `alerts.yml`);
- `InsightFlowDiskUsageHigh` — node filesystem > 80% for 10 minutes.

The stack is optional. Prometheus/Grafana add roughly 400–600 MB of memory; on a
4 GB VM prefer an 8 GB VM or a separate monitoring host. Prometheus retention is
15 days.

## CI/CD

- PR: lint, full SQLite tests, PostgreSQL security tests, Docker image build.
- Tag/manual: `.github/workflows/release.yml` pushes `ghcr.io/yaoyao813/insightflow`.
- Manual build-from-source: `deploy/deploy.sh`.
- Manual image deploy: `.github/workflows/deploy.yml` (`workflow_dispatch` only).

### Image deploy workflow

The workflow is deliberately manual and gated by a protected `production`
GitHub Environment with required reviewers.

Inputs:

- `image_tag`: `latest` or a released tag such as `v0.1.0`;
- `confirm`: must be exactly `deploy`.

Secrets:

| Secret | Purpose |
|---|---|
| `DEPLOY_HOST` | VM hostname/IP |
| `DEPLOY_USER` | SSH user |
| `DEPLOY_PATH` | repository path on the VM |
| `DEPLOY_SSH_KEY` | private key for the deploy user |
| `DEPLOY_KNOWN_HOSTS` | pinned host key line |
| `DEPLOY_DOMAIN` | public TLS domain for the final health check |

Optional repository variable `IMAGE_REPOSITORY` defaults to
`ghcr.io/yaoyao813/insightflow`.

The workflow fetches the tag (`latest` maps to `origin/main`) on the VM with
`git checkout --force`, discarding tracked local changes; `.env.prod` is
untracked and preserved. It then runs `deploy/deploy-image.sh`:

```text
backup PostgreSQL + data/
docker compose pull api
pin IMAGE in .env.prod
init job: alembic + semantic sync + bootstrap_admin + security_check + warehouse + RAG
docker compose up -d
wait for /ready
on failure: retag and restart the previous API image
```

Keep migrations additive so an automatic API rollback remains safe. The
workflow does not roll back database migrations.

## Security operations

### Secrets

- Keep `.env.prod` mode `600`, never commit it.
- Prefer a cloud secret manager and inject environment variables at deploy time.
- Rotate `JWT_SECRET` and `LLM_API_KEY` on a schedule; old JWTs become invalid.

### Identity

- `python -m app.db.bootstrap_admin` creates/rotates one admin user without
  seeding demo accounts.
- Production config rejects `JWT_SECRET=change-me` and a missing LLM key.
- SSO/OIDC and self-service user provisioning are not implemented yet; for the
  pilot, manage users through a controlled admin process.

### Network and data

- Only Caddy exposes 80/443; API/Redis stay on the Docker network.
- Managed PostgreSQL should be private; enable TLS in `DATABASE_URL`.
- Keep `data/` on a persistent disk; it contains DuckDB and Chroma.
- Restrict outbound traffic to the LLM endpoint, PostgreSQL and package/image
  registries.
- Audit rows are append-only at the application layer; grant DB roles without
  UPDATE/DELETE on `query_audit`.
- `agent_run.result_snapshot` stores the bounded executed result (up to
  `QUERY_MAX_ROWS`) for deterministic exports. It follows the same retention as
  agent runs and is only readable through the owner/admin export endpoint.

### LLM

- Do not send secrets/PII in prompts.
- Keep `LLM_THINKING=false` for the current flash deployment.
- Set per-user rate limits and a daily token budget.
- Add prompt-injection regression cases before opening to untrusted users.

## Backup and restore

```bash
./backup.sh
# backups/postgres-<ts>.sql
# backups/data-<ts>.tar.gz
```

Restore:

1. restore PostgreSQL dump into the managed instance;
2. restore `data/` from the archive;
3. run `alembic upgrade head`;
4. start API and check `/ready`.

## Known limits

- Single API replica; Chroma/DuckDB are local volumes.
- No HA/failover for the VM or Redis.
- No SSO/multi-tenant user provisioning yet.
- No automated dashboard stack; metrics endpoint is ready for Prometheus.
