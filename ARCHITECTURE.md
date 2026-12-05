# InsightFlow 系统架构

> 版本：v0.1（规划稿）  
> 关联文档：[PROJECT.md](PROJECT.md)、[DATABASE.md](DATABASE.md)、[API.md](API.md)

---

## 1. 架构原则

1. **读写分离**：只读分析库/只读副本，永不写 OLTP。
2. **语义层优先**：指标口径先定义，再生成 SQL；Agent 不得自创指标。
3. **确定性护栏优先**：能用代码校验的，不靠提示词。
4. **契约优先**：工具、指标、API、数据源都有显式 schema。
5. **单 Agent 先行**：只有失败案例证明需要拆解时，才引入多 Agent。
6. **评测驱动**：每次改动都要跑同一套评测，指标可回归。
7. **可解释/可审计**：每次回答都有 SQL、证据、工具轨迹、审计记录。
8. **按需选型**：不为了关键词堆 Milvus/ClickHouse/K8s。

---

## 2. 系统上下文

```mermaid
flowchart LR
    U[运营 / 财务 / 管理层 / 分析师] -->|自然语言| FE[Web 对话页]
    FE -->|HTTPS / SSE| API[FastAPI]
    API --> AUTH[认证 / RBAC]
    AUTH --> CTX[ContextAssembler]
    CTX --> ORCH[LangGraph 编排]
    ORCH --> TOOLS[工具层]
    TOOLS --> SEM[语义层 / RAG]
    TOOLS --> GOV[SQL 治理]
    GOV --> OLAP[(只读分析库 DuckDB / MySQL RO)]
    SEM --> VEC[(Chroma / pgvector)]
    API --> PG[(PostgreSQL 元数据/审计/评测)]
    ORCH --> REDIS[(Redis 会话/缓存)]
    ORCH --> LLM[LLM API]
    TOOLS --> CHART[图表生成]
    CHART --> FE
    FM[FlashMall OLTP] -.只读副本/导出.-> OLAP
```

---

## 3. 分层架构

### 3.1 用户层

- Web 对话页：输入问题、展示流式状态、SQL、表格、图表、结论、引用。
- 管理页（可选）：查看审计、评测结果、记忆审批。

### 3.2 接入层（FastAPI）

- 认证：JWT / Cookie / 企业 SSO（可插拔 `UserResolver`）。
- 鉴权：RBAC scope 校验。
- 参数校验：Pydantic v2。
- 流式输出：SSE。
- 限流：Redis 令牌桶。
- 请求 ID / Trace ID 注入。

### 3.3 上下文层（ContextAssembler）

职责：在调用 LLM 前，把“当前问题需要的最小上下文”组装出来。

输入：

- 用户身份、角色、数据源权限；
- 当前问题、会话历史、会话摘要；
- 语义层检索结果（指标/术语/join）；
- Schema 片段（只给相关表/列）；
- few-shot 历史 Q-SQL；
- 用户/组织记忆；
- 工具结果（多轮时）。

输出：

- system prompt；
- 上下文片段列表（带来源/优先级）；
- token 预算分配；
- 被裁剪/压缩的记录（用于 trace）。

预算建议（可配置）：

| 片段 | 预算 |
|---|---|
| 系统提示 + 规则 | 10% |
| 角色/权限 | 5% |
| 指标/术语 | 20% |
| Schema | 20% |
| few-shot | 15% |
| 会话摘要 | 15% |
| 工具结果 | 15% |

压缩策略：

- 大结果只保留 top-k + 统计摘要；
- Schema 只保留相关表和列；
- 历史对话保留最近 N 轮 + 摘要；
- 关键事实（时间范围、指标口径、权限）永不压缩。

### 3.4 编排层（LangGraph）

- 单 Agent 图（MVP）
- 多 Agent 图（Phase 2）
- 状态定义、条件边、重试/重规划上限
- checkpoint（Redis/Postgres）
- 人工澄清/确认（可选 interrupt）

### 3.5 工具层

统一工具契约（Pydantic 入参/出参），禁止 Agent 直接访问数据库。

| 工具 | 作用 | 权限 |
|---|---|---|
| `semantic_search` | 检索指标/术语/文档/历史 SQL | 所有问数角色 |
| `schema_lookup` | 查表/字段元数据 | 所有问数角色 |
| `metric_lookup` | 查指标定义/口径 | 所有问数角色 |
| `sql_validate` | SQL AST 治理校验 | 内部 |
| `sql_execute` | 只读执行 | 内部，受 RBAC/RLS |
| `visualize` | 生成图表 | 所有问数角色 |
| `memory_search` | 检索用户/组织/长期记忆 | 按角色 |
| `memory_write` | 写入候选记忆 | 需审批 |
| `glossary_lookup` | 术语解释 | 所有问数角色 |

### 3.6 知识与数据层

- PostgreSQL：元数据、会话、审计、评测、记忆。
- DuckDB / MySQL 只读副本 / ClickHouse：分析数据。
- Chroma / pgvector / Milvus：向量检索。
- Redis：会话 checkpoint、缓存、限流。

### 3.7 评测与可观测层

- Eval Runner：固定评测集、指标计算、回归对比。
- Trace：`agent_run`、`tool_call`、`query_audit`。
- 日志：结构化 JSON。
- 可选：Langfuse / OpenTelemetry。

---

## 4. 模块划分

```text
insightflow/
  app/
    main.py                 # FastAPI 入口
    api/
      deps.py               # 认证、DB、权限依赖
      routes/
        chat.py             # 对话/SSE
        conversations.py
        metrics.py
        schema.py
        audit.py
        evals.py
        memories.py
        feedback.py
        health.py
    core/
      config.py             # 环境变量
      security.py           # JWT、密码、scope
      logging.py
      errors.py
      rate_limit.py
    graph/
      state.py              # AgentState
      builder.py            # 单 Agent / 多 Agent 图
      nodes/
        assemble_context.py
        plan.py
        retrieve_semantics.py
        generate_sql.py
        review_sql.py
        execute_sql.py
        analyze.py
        report.py
        observe.py
        synthesize.py
        finalize.py
      routing.py            # 条件边
    agents/
      planner.py
      metric.py
      sql.py
      reviewer.py
      analyst.py
      reporter.py
      observer.py
      synthesis.py
    tools/
      semantic_search.py
      schema_lookup.py
      metric_lookup.py
      sql_validate.py
      sql_execute.py
      visualize.py
      memory.py
      registry.py
    semantic/
      loader.py
      models.py
      validator.py
      metrics/*.yaml
      glossary.yaml
      joins.yaml
      schema/*.yaml
    rag/
      ingest.py
      chunking.py
      embeddings.py
      retrieval.py
      rerank.py
      citations.py
    memory/
      session.py
      user.py
      org.py
      long_term.py
      approval.py
    context/
      assembler.py
      budget.py
      compression.py
      prompts.py
    db/
      session.py            # PostgreSQL 连接
      models.py             # SQLAlchemy
      init.py               # 建表/种子/内置角色
      repositories/         # 数据访问
    data/
      olap.py               # DuckDB/MySQL RO 连接
      build_warehouse.py    # 从 Parquet/CSV 构建
      sync_flashmall.py     # 只读同步 FlashMall
      audit.py              # 审计写入
    sql/
      guard.py              # SQLGlot 治理
      policies.py           # 白名单/RLS/脱敏
      executor.py           # 只读执行
      limits.py
    evals/
      suites/*.json
      runner.py
      metrics.py
      report.py
    observability/
      trace.py
      metrics.py
  tests/
    unit/
    integration/
    security/
    evals/
  docker/
  docker-compose.yml
  docs/
```

---

## 5. 一次请求的生命周期

```mermaid
sequenceDiagram
    participant U as 用户
    participant FE as Web
    participant API as FastAPI
    participant AUTH as 认证/权限
    participant CTX as ContextAssembler
    participant G as LangGraph
    participant T as 工具层
    participant S as 语义层/RAG
    participant SQL as SQL 治理
    participant DB as 只读分析库
    participant PG as PostgreSQL

    U->>FE: 为什么本月 GMV 下降 12%？
    FE->>API: POST /api/v1/chat (SSE)
    API->>AUTH: JWT + RBAC
    AUTH-->>API: UserContext
    API->>CTX: 组装上下文
    CTX->>S: 检索 GMV/渠道/品类/退款指标
    S-->>CTX: 指标 + Schema + few-shot
    CTX-->>G: prompt + context
    G->>T: 生成计划 / 调工具
    T->>SQL: 校验候选 SQL
    SQL-->>T: 通过/拒绝/改写
    T->>DB: 只读执行
    DB-->>T: 结果集
    T->>PG: 写审计/trace
    G-->>API: 分析结论 + 图表
    API-->>FE: SSE 事件流
    FE-->>U: 结论 + 证据 + 图表 + SQL
```

---

## 6. Agent 工作流

### 6.1 单 Agent（MVP）

```mermaid
flowchart TD
    START([用户问题]) --> ASSEMBLE[assemble_context]
    ASSEMBLE --> UNDERSTAND[understand_intent]
    UNDERSTAND -->|信息不足| CLARIFY[clarify / 追问]
    UNDERSTAND --> RETRIEVE[retrieve_semantics]
    RETRIEVE --> GEN[generate_sql]
    GEN --> REVIEW[review_sql]
    REVIEW -->|不通过| REPAIR[repair_sql]
    REPAIR --> REVIEW
    REVIEW -->|通过| EXEC[execute_sql]
    EXEC -->|失败| REPAIR
    EXEC --> ANALYZE[analyze_result]
    ANALYZE --> REPORT[report]
    REPORT --> END([回答])
    CLARIFY --> END
```

节点职责：

| 节点 | 职责 | 失败处理 |
|---|---|---|
| `assemble_context` | 组装用户/角色/语义/记忆 | 缺上下文则降级 |
| `understand_intent` | 意图、指标、时间、维度、歧义 | 缺关键槽位 → 追问 |
| `retrieve_semantics` | 检索指标/术语/Schema/Q-SQL | 无结果 → 澄清或拒绝 |
| `generate_sql` | 生成候选 SQL | 解析失败 → 重试上限 2 |
| `review_sql` | SQLGlot AST、白名单、RLS、限额 | 拒绝 → 返回原因/改写 |
| `execute_sql` | 只读执行 | 超时/错误 → 重试或解释 |
| `analyze_result` | 趋势/异常/TopN/对比 | 空结果 → 说明原因 |
| `report` | 图表 + 结论 + 引用 + SQL | — |

### 6.2 多 Agent（可选实验）

实现范围：默认 `AGENT_MODE=auto` 按问题路由；分析型问题启用
Planner + Observer + Synthesis，简单查询仍走单 Agent。每个子问题复用单 Agent 的
intent → SQL → guard → 只读执行路径。详见
[docs/MULTI_AGENT.md](docs/MULTI_AGENT.md)。下方为完整目标架构。

```mermaid
flowchart TD
    Q([复杂问题]) --> P[Planner]
    P --> O[Orchestrator]
    O --> M[Metric/Schema Agent]
    O --> S[SQL Agent]
    O --> R[SQL Reviewer]
    O --> A[Analyst]
    M --> OBS[Observer]
    S --> OBS
    R --> OBS
    A --> OBS
    OBS -->|证据缺口/冲突| P
    OBS --> SYN[Synthesis]
    SYN --> REP[Reporter]
    REP --> OUT([综合结论])
```

角色职责：

- **Planner**：把问题拆成有依赖的子任务（DAG），标注每个任务需要的指标/数据/证据。
- **Orchestrator**：按依赖调度，可并行任务并行执行，失败任务跳过后续依赖。
- **Metric/Schema Agent**：检索并校验指标口径、表、字段、join。
- **SQL Agent**：根据任务生成 SQL。
- **SQL Reviewer**：治理校验 + 风险判断。
- **Analyst**：解释子结果，标记异常/趋势。
- **Observer**：检查证据缺口、结论冲突、权限/安全条件。
- **Synthesis**：合并子结论，输出统一建议。
- **Reporter**：最终图表 + 结论 + 引用。

约束：

- 最大步数：20（可配置）
- 最大重规划：1–2 次
- 单任务最大重试：2 次
- 任务失败：标记 skipped，不无限重试
- 证据不足：明确列出缺口，不编造
- 多 Agent 必须与单 Agent 基线对比，证明准确率/证据质量提升

### 6.3 AgentState

```python
class AgentState(TypedDict, total=False):
    request_id: str
    conversation_id: str
    user: UserContext
    question: str
    intent: str
    slots: dict
    plan: list[Task]
    current_task_id: str | None
    evidence: list[Evidence]
    candidate_sql: str | None
    validated_sql: str | None
    query_result: QueryResult | None
    analysis: str | None
    chart_spec: dict | None
    answer: str | None
    citations: list[Citation]
    errors: list[AgentError]
    step_count: int
    replan_count: int
    trace: list[TraceEvent]
```

---

## 7. RAG 管线

```mermaid
flowchart LR
    DOC[指标/术语/Schema/文档/Q-SQL] --> PARSE[解析]
    PARSE --> CHUNK[结构感知切分]
    CHUNK --> EMB[Embedding]
    EMB --> VEC[(向量库)]
    CHUNK --> BM25[(关键词索引)]
    Q[用户问题] --> QEMB[Query Embedding]
    QEMB --> VEC
    Q --> BM25
    VEC --> RRF[RRF 融合]
    BM25 --> RRF
    RRF --> RERANK[Rerank]
    RERANK --> TOPK[Top-K + 引用]
```

要求：

- 按文档结构切分（标题/段落/表格/代码块），不按固定字符硬切。
- 混合检索：BM25 + 向量，RRF 融合，Rerank 重排。
- 每条证据带 `source_type`、`source_id`、`title`、`snippet`、`score`、`url`。
- 按数据源/角色过滤，避免跨租户检索。
- 无结果时明确“没有找到依据”，不得让 LLM 编造。
- 历史 Q-SQL 只检索已批准/成功的样本。

---

## 8. 记忆架构

| 层级 | 存储 | 内容 | TTL/治理 |
|---|---|---|---|
| L1 会话 | Redis/Postgres checkpoint | 当前对话、工具结果、中间状态 | 会话结束/7 天 |
| L2 用户 | PostgreSQL + 向量 | 常用指标、维度、口径偏好、角色 | 用户可删除 |
| L3 组织 | PostgreSQL + 向量 | 已批准指标定义、业务规则、查询模式 | 管理员审批 |
| L4 长期 | 向量库 | 历史 Q-SQL、文档、复盘 | 审批后入库 |

写入路径：

```text
对话/分析 → 候选记忆（memory_candidate）→ 人工审批 → memory_item → 向量/结构化存储
```

读取路径：

```text
ContextAssembler → 按用户/角色/数据源检索 → 排序/去重 → 注入 prompt
```

原则：

- 未批准的记忆不参与召回。
- 记忆带来源、置信度、有效期、owner。
- 用户/组织记忆隔离，不能被其他租户检索。
- 记忆写入不记录敏感数据（PII 脱敏）。

---

## 9. SQL 治理管线

```mermaid
flowchart TD
    SQL[候选 SQL] --> PARSE[SQLGlot 解析]
    PARSE -->|解析失败| REJECT[拒绝]
    PARSE --> STMT{单条语句?}
    STMT -->|否| REJECT
    STMT --> TYPE{SELECT/WITH?}
    TYPE -->|否| REJECT
    TYPE --> TABLES[表/列白名单]
    TABLES -->|越权| REJECT
    TABLES --> FUNC[危险函数/系统表检查]
    FUNC -->|命中| REJECT
    FUNC --> RLS[注入 RLS 过滤]
    RLS --> LIMIT[注入/收紧 LIMIT]
    LIMIT --> TIMEOUT[设置超时]
    TIMEOUT --> EXEC[只读执行]
    EXEC --> AUDIT[审计]
    AUDIT --> RESULT[结果]
```

规则：

- 只允许 `SELECT` / `WITH ... SELECT`；CTE 不能被误判为非 SELECT。
- 禁止 DDL/DML/`COPY`/`ATTACH`/`PRAGMA`/`CALL`/`EXEC`。
- 表/列必须命中白名单；系统表、元数据表默认拒绝。
- 危险函数（如文件读写、网络、命令执行）拒绝。
- 自动注入 `LIMIT`（默认 1000，最大 10000）；已有 LIMIT 取更小值。
- 查询超时（默认 30s）。
- RLS 在 SQL 层强制执行，不能只靠应用层过滤。
- 只读账号/只读副本；连接设置 `read_only`。
- 每条 SQL 落 `query_audit`：用户、问题、SQL、参数、耗时、行数、是否拦截、原因。
- 拦截也要审计。

---

## 10. 数据层

| 存储 | 用途 | 选型 |
|---|---|---|
| PostgreSQL | 用户、角色、指标、Schema、会话、审计、评测、记忆 | 必选 |
| DuckDB | 本地分析数据（Parquet/CSV 快照） | MVP |
| MySQL 只读副本 | 直接分析 FlashMall 数据 | 可选 |
| ClickHouse | 大规模 OLAP | 可选 |
| Chroma/pgvector | 语义检索 | MVP |
| Milvus | 大规模向量检索 | 可选 |
| Redis | checkpoint、缓存、限流 | 必选 |

原则：

- 分析查询只读；不写 OLTP。
- 数据同步：离线导出/只读副本/CDC（可选）。
- Schema 版本化；数据源变更要重新生成 catalog。
- 金额用 `DECIMAL(18,2)`；时间统一 `Asia/Shanghai`，存储 `TIMESTAMPTZ`。

---

## 11. 评测与可观测

### 11.1 Trace

每次请求记录：

- `agent_run`：问题、用户、角色、状态、耗时、token、模型、最终答案；
- `tool_call`：工具名、参数、结果摘要、耗时、成功/失败；
- `query_audit`：SQL、数据源、行数、拦截原因；
- `eval_result`：评测集、用例、期望、实际、指标、失败分类。

### 11.2 Eval

- 固定评测集（JSON）；
- `pytest` + 自定义 runner；
- 指标：执行准确率、结果匹配、有效 SQL、拦截率、澄清率、延迟、token；
- 回归对比：同一 suite + 同一配置，比较改动前后；
- 可选：RAGAS 评估 RAG 的 context precision/recall/faithfulness。

### 11.3 日志

- 结构化 JSON；
- 请求 ID / trace ID 贯穿；
- 不记录完整 PII；SQL 中的敏感字段脱敏；
- 错误分级：用户错误 / 系统错误 / LLM 错误 / 工具错误。

---

## 12. 部署拓扑

```text
docker-compose
  ├─ api            FastAPI (uvicorn)
  ├─ postgres       PostgreSQL 16
  ├─ redis          Redis 7
  ├─ chroma         Chroma (optional)
  ├─ worker         eval / ingestion (optional)
  └─ web            Next.js/Vue (optional)
```

本地开发：

- DuckDB 文件挂载；
- Postgres/Redis 用容器；
- Chroma 可本地持久化；
- `.env` 管理密钥，不入库。

生产化（非本项目目标）：

- K8s、多副本、读写分离、对象存储、密钥管理、审计归档、告警。

---

## 13. 关键设计决策

| 决策 | 选择 | 理由 |
|---|---|---|
| 是否 fork Vanna | 否 | 已归档、SQL 层不安全、文档坏；只借工具/SSE 思路 |
| 是否 fork DB-GPT | 否 | 太大、改不动、容易变成部署项目 |
| 是否用 DevFlow 源码 | 否 | 付费课程、同质化、非官方仓库；只借架构 |
| Agent 框架 | LangGraph | 已熟悉、活跃、状态机/多 Agent/checkpoint |
| SQL 解析 | SQLGlot | 方言感知、AST 可操作 |
| OLAP | DuckDB → MySQL RO → ClickHouse | 先零运维，再按数据量升级 |
| 向量库 | Chroma/pgvector → Milvus | 按规模升级，不为关键词堆组件 |
| 单/多 Agent | 单 Agent 先行 | 避免过度设计，失败案例驱动 |
| 权限 | SQL 层 RLS + RBAC | 防止应用层过滤被绕过 |
| 评测 | 固定集 + 执行准确率 | 可回归、可量化 |
| 前端 | 简单对话页 | 核心是后端/Agent，不做 BI 设计器 |

---

## 14. 扩展点

- 新数据源：实现 `DataSourceAdapter`（连接、schema、方言、限额）。
- 新指标：改 `semantic/metrics/*.yaml`，加测试。
- 新工具：实现 `Tool` 契约，注册到 `tools/registry.py`。
- 新 Agent：实现 `BaseAgent`，加入图；先用单 Agent 基线证明必要性。
- 新权限策略：实现 `Policy`（RBAC/RLS/脱敏）。
- 新评测：加 `evals/suites/*.json`，跑回归。
- 新模型：实现 `LlmClient` 适配器。
- 可观测：接入 Langfuse/OTel。
- 审批：接入 `interrupt()` 做高风险查询/长查询确认。

---

## 15. 与 FlashMall 的集成方式

1. **离线快照（推荐 MVP）**  
   FlashMall MySQL → 导出订单/商品/用户/退款 → Parquet/DuckDB。  
   优点：零侵入、可复现；缺点：非实时。

2. **只读副本**  
   为 FlashMall 建 MySQL read replica，InsightFlow 用只读账号连接。  
   优点：准实时；缺点：需要运维副本。

3. **CDC（可选）**  
   MySQL binlog → Kafka/ClickHouse。  
   优点：实时 OLAP；缺点：复杂度高，非 MVP 必需。

**任何方式都不允许 InsightFlow 写 FlashMall OLTP。**
