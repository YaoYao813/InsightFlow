# InsightFlow

只读的企业级经营分析平台：自然语言问题 → 语义层 → SQL 生成 → SQL 治理 → 只读执行 → 分析/图表/结论，全程可审计、可评测。

> InsightFlow 只读分析。它不写 FlashMall OLTP、不建活动、不调库存、不进入秒杀主链路。

文档地图：[PROJECT.md](PROJECT.md) · [ARCHITECTURE.md](ARCHITECTURE.md) · [DATABASE.md](DATABASE.md) · [API.md](API.md) · [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md) · [TEST_PLAN.md](TEST_PLAN.md) · [CLAUDE.md](CLAUDE.md)

## 当前阶段

Phase 0 + Phase 1（工程骨架、元数据层、DuckDB 星型模型、语义层、SQL 治理基础、评测 runner 骨架、测试）。
RAG、多 Agent、记忆、前端、真实 LLM 调用不在本阶段范围内。

## 快速开始

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cp .env.example .env

# 可选：本地基础设施。没有 PostgreSQL 时，测试使用 SQLite（aiosqlite）。
docker compose up -d postgres redis

# 构建 DuckDB 分析快照（固定随机种子，可复现）
python -m app.data.build_warehouse

# 校验语义层（--sync 需要 PostgreSQL 可用）
python -m app.semantic.loader --validate

# 运行 API
uvicorn app.main:app --reload --port 8000
# http://127.0.0.1:8000/docs

# 评测（Phase 1 使用规则生成器验证 runner，不调用 LLM）
python -m app.evals.run --suite smoke

# 质量
ruff check .
ruff format --check .
pytest tests/unit tests/integration tests/security -q
pytest tests/evals -q -m "not slow"
```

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
