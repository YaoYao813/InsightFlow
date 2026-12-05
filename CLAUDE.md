# CLAUDE.md — InsightFlow 项目开发约定

> 本文件面向在本仓库工作的编码 Agent / 开发者。  
> 先读 [PROJECT.md](PROJECT.md) 和 [ARCHITECTURE.md](ARCHITECTURE.md)。

---

## 1. 项目一句话

InsightFlow 是一个只读的企业级多智能体经营分析平台：自然语言问题 → 语义层检索 → SQL 生成 → SQL 安全治理 → 只读执行 → 分析/图表/结论，全程可审计、可评测。

**它不是 FlashMall 的功能模块，不写业务库，不建活动、不调库存。**

---

## 2. 快速命令

```bash
# 安装
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

# 配置
cp .env.example .env               # 填 LLM_API_KEY / DATABASE_URL 等

# 基础设施
docker compose up -d postgres redis

# 初始化
python -m app.db.init
python -m app.data.build_warehouse
python -m app.semantic.loader --validate
python -m app.evals.load --suite smoke

# 运行
uvicorn app.main:app --reload --port 8000
# 打开 http://127.0.0.1:8000/docs

# 测试
pytest -q
pytest tests/unit -q
pytest tests/integration -q
pytest tests/security -q
pytest tests/evals -q -m "not slow"

# 评测
python -m app.evals.run --suite smoke
python -m app.evals.run --suite full

# 质量
ruff check .
ruff format --check .
mypy app                          # 可选

# Docker
docker compose up --build
```

Windows 使用 `.venv\Scripts\activate`；路径用 `Path`/`pathlib`，不要硬编码 `/`。

---

## 3. 目录速查

```text
app/api/            FastAPI 路由（薄层，不写业务逻辑）
app/core/           config/security/logging/errors
app/graph/          LangGraph 状态、节点、路由
app/agents/         Planner/Metric/SQL/Reviewer/Analyst/Reporter/Observer/Synthesis
app/tools/          工具契约与实现
app/semantic/       指标/术语/join/schema YAML + loader
app/rag/            解析/切分/检索/rerank/引用
app/memory/         L1–L4 记忆
app/context/        ContextAssembler/预算/压缩
app/sql/            SQLGlot 治理、策略、只读执行
app/data/           PostgreSQL/OLAP/仓储
app/evals/          评测集、runner、指标、报告
tests/              unit/integration/security/evals
docs/               PROJECT/ARCHITECTURE/DATABASE/API/PLAN/TEST
```

---

## 4. 架构不变量（必须遵守）

1. **只读**：任何代码不得写 OLTP/分析库；`data_source.is_read_only` 必须为 true。
2. **SQL 必经治理**：所有 SQL 必须经过 `app/sql/guard.py` 的 AST 校验、白名单、限额、超时；禁止 `cursor.execute` 裸调。
3. **Agent 不直连数据库**：只能通过工具（`app/tools/`）；工具内部才可调用 `ReadOnlyExecutor`。
4. **语义层是唯一口径**：指标定义只能来自 `semantic/metrics/*.yaml` + `metric_definition`；Agent 不得自创指标算法。
5. **每次查询必审计**：`query_audit` 记录 SQL、用户、耗时、行数、拦截原因；拦截也要记录。
6. **权限在 SQL 层**：RBAC + RLS + 脱敏必须在执行前强制执行，不能只靠 prompt 或应用层过滤。
7. **单 Agent 先行**：没有失败案例和对比数据，不要引入多 Agent。
8. **契约优先**：工具入参/出参、API 请求/响应用 Pydantic v2；禁止裸 `dict`。
9. **确定性护栏优先**：能用代码校验的，不靠提示词。
10. **不 fork 大平台**：不要引入 Vanna/DB-GPT/DevFlow 源码作为底座；只参考设计。

---

## 5. 编码规范

- Python 3.11+；`from __future__ import annotations` 视需要。
- 全量类型标注；公共函数必须有 docstring。
- 异步优先；阻塞 IO 用 `run_in_executor`/线程池。
- Pydantic v2：`model_validate` / `model_dump`；不使用 v1 API。
- 金额用 `Decimal`，不用 `float`；时间统一 `Asia/Shanghai`，存 `TIMESTAMPTZ`。
- 日志用结构化 JSON；带 `request_id`/`run_id`；不记录 PII 明文。
- 异常分层：`ValidationError`、`PermissionError`、`SqlGuardError`、`QueryTimeout`、`ToolError`、`LlmError`；API 统一转换。
- 不吞异常；错误信息对用户可读，对日志保留堆栈。
- 注释解释“为什么”，不解释“是什么”。
- 禁止在代码中硬编码密钥/连接串；用 `.env`/密钥管理。
- 文件读写用 `pathlib`；不要依赖当前工作目录。

---

## 6. 如何新增一个指标

1. 在 `app/semantic/metrics/<domain>.yaml` 添加：

```yaml
metrics:
  refund_rate:
    display_name: 退款率
    description: 退款金额 / GMV，按退款时间统计
    sql_expression: "SUM(r.refund_amount) / NULLIF(SUM(o.pay_amount), 0)"
    source_table: fact_order
    default_time_column: order_date_key
    dimensions: [date, channel, category]
    owner: finance
    access_roles: [finance, admin]
```

2. 运行 `python -m app.semantic.loader --validate`。
3. 同步到 PostgreSQL（loader 自动 upsert）。
4. 在 `tests/unit/test_semantic_loader.py` 加校验用例。
5. 在评测集加 1–2 条问题。
6. 不要改 Agent 代码；指标应通过语义层生效。

---

## 7. 如何新增一个工具

1. 在 `app/tools/<name>.py` 定义 Pydantic 入参/出参。
2. 实现 `async def run(args, context) -> Result`；不得直接写库。
3. 在 `app/tools/registry.py` 注册，声明所需 scope。
4. 加单元测试 + 集成测试（DuckDB fixture）。
5. 更新 `docs/API.md`/工具契约（如对外暴露）。
6. 如涉及 SQL，必须走 `SqlGuard` + `ReadOnlyExecutor`。

---

## 8. 如何新增一个 Agent

1. 先证明单 Agent 在同一评测集上失败（记录失败案例）。
2. 在 `app/agents/<name>.py` 实现 `BaseAgent`：输入/输出 Pydantic 模型、职责、可用工具。
3. 在 `app/graph/nodes/` 加节点，`builder.py` 加边。
4. 设置最大步数/重试/超时；失败可跳过。
5. 加测试：正常、证据不足、工具异常、权限拒绝、冲突。
6. 跑单 vs 多对比；无提升则不要合并。

---

## 9. 如何新增一个 API

1. 在 `app/api/routes/<domain>.py` 定义路由；使用 Pydantic 请求/响应。
2. 加认证/scope 依赖（`app/api/deps.py`）。
3. 业务逻辑放 service/agent，不写在路由里。
4. 加错误映射；统一响应封套。
5. 加 API 测试（401/403/400/200）。
6. 更新 `docs/API.md`。

---

## 10. 测试要求

- 新功能必须带测试；bug 修复必须带回归测试。
- 单元测试不依赖网络/LLM；用 fake/mock。
- SQL 相关必须加安全用例（见 TEST_PLAN.md SG/RB）。
- Agent 相关必须跑评测 smoke；准确率不得低于基线 -2%。
- 测试数据用固定 seed；不放真实 PII。
- 提交前跑：`ruff check . && pytest -q`。

---

## 11. 安全红线

- 禁止写 OLTP/分析库。
- 禁止绕过 `SqlGuard` 执行 SQL。
- 禁止在 prompt/日志/审计中放明文 PII/密钥。
- 禁止把用户输入拼进 SQL；参数化/白名单。
- 禁止跨租户/跨角色检索。
- 禁止无 LIMIT/无超时的大查询。
- 禁止把 `query/execute` 暴露给非 admin。
- 禁止用 `eval`/`exec`/`pickle` 处理不可信输入。

---

## 12. 常见坑

| 坑 | 正确做法 |
|---|---|
| CTE 被当成非 SELECT | 用 SQLGlot AST 判断根节点，不按首 token |
| SQL 前有注释 | AST 解析，不字符串匹配 |
| 多语句 | 解析后只允许 1 条 |
| 已有 LIMIT 再包一层 | 取更小值，不重复包 |
| RLS 被 CTE/子查询绕过 | 在 AST/执行层强制，不只改外层 WHERE |
| 金额浮点误差 | Decimal + 容差比较 |
| 时区跨天 | 统一 Asia/Shanghai；测试 23:59:59 |
| 大结果 OOM | 限额 + 流式/截断 + 压缩 |
| 上下文丢关键事实 | 压缩时保留时间/口径/权限 |
| LLM 非确定性 | 温度 0 + 固定评测集 + 记录版本 |
| 多 Agent 空转 | 最大步数/重规划/失败跳过 |
| 权限只在前端 | 后端 + SQL 层双重校验 |

---

## 13. Definition of Done

- [ ] 代码 + 类型 + docstring
- [ ] 单元/集成/安全测试
- [ ] 评测回归（如涉及 Agent/SQL）
- [ ] API/文档同步
- [ ] 审计/trace 可查
- [ ] 无 PII/密钥泄漏
- [ ] `ruff check` + `pytest` 通过
- [ ] 失败路径有可读错误
- [ ] 指标可复现（命令 + 版本）

---

## 14. 文档地图

| 文档 | 内容 |
|---|---|
| [PROJECT.md](PROJECT.md) | 目标、范围、技术栈、指标 |
| [ARCHITECTURE.md](ARCHITECTURE.md) | 架构、模块、Agent 工作流 |
| [DATABASE.md](DATABASE.md) | 表结构、关系、索引、治理 |
| [API.md](API.md) | 接口、SSE、错误码 |
| [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md) | 阶段、任务、依赖 |
| [TEST_PLAN.md](TEST_PLAN.md) | 测试用例、验收标准 |

---

## 15. 环境变量（示例）

```dotenv
APP_ENV=dev
LOG_LEVEL=INFO

DATABASE_URL=postgresql+asyncpg://insightflow:insightflow@localhost:5432/insightflow
REDIS_URL=redis://localhost:6379/0
DUCKDB_PATH=./data/warehouse.duckdb
CHROMA_PATH=./data/chroma

LLM_API_KEY=...
LLM_BASE_URL=https://api.deepseek.com
LLM_MODEL=deepseek-flash
LLM_THINKING=false
LLM_TEMPERATURE=0

JWT_SECRET=change-me
JWT_EXPIRE_MINUTES=60

EVAL_SUITE_DIR=./app/evals/suites
QUERY_MAX_ROWS=1000
QUERY_TIMEOUT_MS=30000
CONTEXT_TOKEN_BUDGET=32000
```

**任何密钥不得提交到 Git。**

---

## 16. 提交前检查清单

```bash
ruff check .
ruff format --check .
pytest tests/unit tests/integration tests/security -q
pytest tests/evals -q -m "not slow"
docker build -t insightflow:dev .   # 可选
```

如果改了 SQL 治理/权限/评测，必须同时更新：
- `TEST_PLAN.md` 对应用例
- `docs/API.md`（如接口变化）
- 评测报告/基线
