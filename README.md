# InsightFlow

只读的企业级经营分析平台：自然语言问题 → 语义层 → SQL 生成 → SQL 治理 → 只读执行 → 分析/图表/结论，全程可审计、可评测。

> InsightFlow 只读分析。它不写 FlashMall OLTP、不建活动、不调库存、不进入秒杀主链路。

文档地图：[PROJECT.md](PROJECT.md) · [ARCHITECTURE.md](ARCHITECTURE.md) · [DATABASE.md](DATABASE.md) · [API.md](API.md) · [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md) · [TEST_PLAN.md](TEST_PLAN.md) · [CLAUDE.md](CLAUDE.md) · [Baseline](docs/BASELINE.md) · [Eval report](docs/EVAL_REPORT.md) · [Release eval](docs/RELEASE_EVAL.md) · [Holdout/hard](docs/HOLDOUT_HARD.md) · [Business eval](docs/BUSINESS_EVAL.md) · [Business baseline](docs/BUSINESS_BASELINE.md) · [Multi-agent](docs/MULTI_AGENT.md) · [Business holdout](docs/BUSINESS_HOLDOUT.md) · [Unseen holdout v2](docs/BUSINESS_HOLDOUT_V2.md) · [Unseen holdout v3](docs/BUSINESS_HOLDOUT_V3.md) · [Production](docs/PRODUCTION.md) · [Security model](docs/SECURITY.md) · [Phase 4A](docs/PHASE4.md) · [Phase 4B](docs/PHASE4B.md) · [Phase 4C](docs/PHASE4C.md) · [Latency](docs/LATENCY.md) · [Phase 6](docs/PHASE6.md) · [Demo](docs/DEMO.md) · [Resume](docs/RESUME.md)

## 当前阶段

Phase 0–6：语义层、SQL 治理、单 Agent NL2SQL、认证/RBAC/RLS/脱敏、关键词+向量混合 RAG、ContextAssembler v2、显式拒答、L1–L3 记忆、阶段延迟观测、80 条评测（当前基线 80/80，P95 约 2.4s）、静态问数 UI、Docker 与审计。
默认 `AGENT_MODE=auto`：简单查询走单 Agent，归因/权衡/追问走 Planner + Observer + Synthesis。`single` / `multi` 可强制单一流水线用于对比。
未实现：L4 向量记忆。

![InsightFlow UI](docs/assets/ui-chat.png)

## 快速开始

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"            # includes Chroma/FastEmbed
cp .env.example .env
# 编辑 .env：LLM_API_KEY、JWT_SECRET（强随机串）；可选 DEMO_PASSWORD

# 本地基础设施（测试无 PostgreSQL 时使用 SQLite）
docker compose up -d postgres redis

# 建元数据表 + 角色/用户/数据源；首次会输出演示账号密码（只打印一次）
python -m app.db.init

# 语义层同步 + DuckDB 快照
python -m app.semantic.loader --validate --sync
# 再跑一次 seed：此时 catalogue 已存在，会安装 operations 的列脱敏策略
python -m app.db.init --seed-only
# 默认拒绝校验：表/列没有策略会失败
python -m app.db.security_check
# 关键词 RAG 语料（指标/术语/Schema/文档/已批准 Q-SQL）
python -m app.rag.ingest
python -m app.data.build_warehouse

# 运行 API + UI
uvicorn app.main:app --reload --port 8000
# UI:   http://127.0.0.1:8000/
# Docs: http://127.0.0.1:8000/docs
```

可选启用 Phase 4B 混合检索（Chroma + 本地中文 embedding）：

```dotenv
VECTOR_BACKEND=chroma
EMBEDDING_BACKEND=fastembed
EMBEDDING_MODEL=BAAI/bge-small-zh-v1.5
```

```bash
python -m app.rag.ingest   # 重新入库并建立向量索引
```

首次使用会下载 ONNX 模型到 `EMBEDDING_CACHE_PATH`；网络受限时可设置
`HF_ENDPOINT=https://hf-mirror.com`。向量不可用时系统自动回退 BM25。

登录并问数：

```bash
TOKEN=$(curl -s -X POST http://127.0.0.1:8000/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"alice","password":"<demo password>"}' | python -c "import sys,json;print(json.load(sys.stdin)['data']['access_token'])")

curl -N -X POST http://127.0.0.1:8000/api/v1/chat \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"message":"2025 年 11 月支付订单数是多少？"}'
```

评测：

```bash
# gold SQL 回放：验证 runner/治理/执行闭环，不代表 NL2SQL 准确率
python -m app.evals.run --suite smoke

# 真实单 Agent 基线：需要 LLM_API_KEY 和已初始化的元数据库（审计写入）
python -m app.evals.run --suite smoke --mode agent

# 80 条完整评测（含安全/拒答）与分阶段延迟
python -m app.evals.run --suite full --mode agent
python -m app.evals.latency --report app/evals/reports/<full-report>.json

# 泛化 30 条 + 难题 20 条（不用于 prompt 调参）
python -m app.evals.run --suite holdout --mode agent
python -m app.evals.run --suite hard --mode agent
python -m app.evals.taxonomy --report app/evals/reports/<report>.json --suite holdout

# 真实业务多轮/归因/权衡
python -m app.evals.business --suite business
```

当前结果（2026-12-08，VM + Chroma，commit `716da82`）：full 80/80、holdout 30/30、
hard 20/20、business 24/24、business_holdout 26/26、business_holdout_v2 16/16、
unseen v3 10/16 baseline（cross-turn 修复后本地重跑 11/16）。详见
[docs/RELEASE_EVAL.md](docs/RELEASE_EVAL.md)。

质量：

```bash
ruff check .
ruff format --check .
pytest tests/unit tests/integration tests/security -q
pytest tests/evals -q
```

> `/chat` 需要登录；`viewer` 只有 `metric:read`，调用 `/chat` 返回 403。
> 演示 RLS：`operations` 只能看到渠道 1–3；`operations` 的邮箱/手机列会被部分脱敏。
> `enforce_rls`/`enforce_masking` 角色缺策略时默认拒绝；`admin` 的绕过是显式 flag。
> `/chat` 默认 10 次/分钟（Redis 或进程内限流），超限返回 429。
> 详见 [docs/SECURITY.md](docs/SECURITY.md)。

## 问数 UI

`GET /` 由 FastAPI 直接托管一个无构建步骤的静态前端：

- 登录、SSE 流式问数、SQL 高亮、结果表、引用来源、阶段耗时；
- 单值结果用 stat tile，时间序列用折线图，其余用排序条形图；
- 结果卡可导出 XLSX/PDF：服务端读取本次运行的有界结果快照，确定性渲染，不重跑 SQL、不调用 LLM；
- 澄清/拒答是独立状态；表格始终保留，图表只是补充；
- 明暗主题、CSP/nosniff/no-referrer 安全头，未使用 `innerHTML` 渲染不可信数据。

演示脚本见 [docs/DEMO.md](docs/DEMO.md)，UI 说明见 [docs/PHASE6.md](docs/PHASE6.md)。

Docker 一键启动：

```bash
docker compose up --build
# UI: http://127.0.0.1:8000/
```

API 容器会依次执行迁移、seed、语义层同步、安全策略校验、RAG 入库、DuckDB 构建，
然后启动 uvicorn；`/health` 健康检查通过后即可访问。首次构建会下载
Chroma/FastEmbed 依赖，耗时取决于网络；可指定镜像源：

```bash
PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple docker compose build
```

## 本地基础设施

### JWT_SECRET

- HS256 建议使用 **至少 32 字节（256 bit）随机值**；`token_urlsafe(48)` 会生成约 64 个 ASCII 字符。
- 生成：`python -c "import secrets; print(secrets.token_urlsafe(48))"`。
- 只写入 `.env`，不要提交；修改后旧 token 全部失效。

### PostgreSQL 三种选择

**A. Docker（推荐，需 Docker Desktop 已启动）**

```bash
docker compose up -d postgres redis
docker compose ps
python -m alembic upgrade head
python -m app.db.init --seed-only
```

`.env` 使用默认的 `postgresql+asyncpg://insightflow:insightflow@localhost:5432/insightflow`。
如 5432 被占用，先停本地 PostgreSQL，或同时修改 compose 端口映射与 `DATABASE_URL`。

**B. 本机安装 PostgreSQL 16**

```sql
CREATE USER insightflow WITH PASSWORD 'insightflow';
CREATE DATABASE insightflow OWNER insightflow;
```

然后在 `.env` 填对应的 `DATABASE_URL`，执行 `python -m alembic upgrade head` + `python -m app.db.init --seed-only`。

**C. SQLite 本地回退（不依赖 PostgreSQL）**

```dotenv
DATABASE_URL=sqlite+aiosqlite:///./data/metadata.db
```

```bash
python -m app.db.init
python -m app.semantic.loader --validate --sync
```

仅用于本地开发/基线；生产仍使用 PostgreSQL。Redis 在 Phase 2 不是必需依赖。

## 关键约束

- 所有 SQL 必须经过 `app/sql/guard.py`（SQLGlot AST、单语句、仅 SELECT/WITH、白名单、LIMIT、超时）。
- Agent/工具不得直连数据库；只有 `ReadOnlyExecutor` 执行只读查询。
- 指标口径只来自 `app/semantic/metrics/*.yaml`，loader 同步到 PostgreSQL。
- 每次查询与拦截写入 `query_audit`。
- 分析库以 DuckDB **read-only** 连接打开；构建脚本只写本地快照文件。

## 存储可移植性说明

业务元数据在生产使用 PostgreSQL 16（Alembic 管理）。为了让单元/集成测试在无 PostgreSQL
的环境也能运行，SQLAlchemy 模型统一使用方言无关类型（`JSON().with_variant(JSONB, "postgresql")`、
`Uuid`、`DateTime(timezone=True)`），测试用 SQLite `aiosqlite`。生产迁移仍只针对 PostgreSQL。
