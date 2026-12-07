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
python -m app.db.bootstrap_admin
python -m app.semantic.loader --validate --sync
python -m app.db.security_check
python -m app.data.build_warehouse
python -m app.rag.ingest
```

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

### Suggested alerts

- `/ready` failing for 2 minutes;
- 5xx rate > 2%;
- HTTP P95 > 5s;
- LLM error/timeout rate > 5%;
- guard rejection spike;
- PostgreSQL connection failures;
- disk usage > 80%;
- daily token cost above budget.

## CI/CD

- PR: lint, full SQLite tests, PostgreSQL security tests, Docker image build.
- Tag/manual: `.github/workflows/release.yml` pushes `ghcr.io/yaoyao813/insightflow`.
- VM deploy is `deploy/deploy.sh`; run it from CI over SSH when the host secret is
  configured, or run manually for the pilot.

Recommended next step: add a protected `production` GitHub Environment with
required reviewers and SSH deploy secrets.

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
- `province`/`region` refund dimensions are still a known semantic gap.
