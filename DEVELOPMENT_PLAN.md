# InsightFlow 开发计划

> 版本：v0.1（规划稿）  
> 关联文档：[PROJECT.md](PROJECT.md)、[ARCHITECTURE.md](ARCHITECTURE.md)、[TEST_PLAN.md](TEST_PLAN.md)

---

## 1. 开发原则

1. **Eval-first**：第一周就建立评测集，后续每次改动都跑回归。
2. **垂直切片**：每周交付一个可运行闭环，不先搭空平台。
3. **Contract-first**：指标、工具、API、数据源先定契约，再写实现。
4. **确定性护栏**：SQLGlot AST、白名单、限额、超时写进代码，不靠提示词。
5. **单 Agent 先行**：多 Agent 必须由失败案例驱动，不能为了架构而架构。
6. **只读安全**：任何阶段都不写 OLTP，不直连生产主库。
7. **可量化**：每个里程碑都有指标，简历数字必须来自真实评测。

---

## 2. 时间总览

| 模式 | 周期 | 范围 |
|---|---|---|
| 全职 | **6 周** | 完整 MVP + 多 Agent + Harness |
| 全职 | **4 周** | 单 Agent + 语义层 + SQL 治理 + 评测（跳过多 Agent/长期记忆） |
| 业余 | **10–12 周** | 全职 6 周计划的 1.5–2 倍 |
| 最小验证 | **2–3 周** | 不建议作为简历主项目；只验证方向 |

> 前置：Python/LangGraph/FastAPI/Redis/Docker 基础；FlashMall 数据可导出或可开只读副本。

---

## 3. 阶段与里程碑

| 里程碑 | 时间 | 交付 | 验收 |
|---|---|---|---|
| **M0 立项** | Day 1–3 | PROJECT/ARCHITECTURE/契约/评测集草案 | 文档评审通过；30 条评测问题 |
| **M1 数据与语义层** | Week 1 | DuckDB/只读副本 + schema catalog + 10 个指标 + 30 条评测 | loader 校验通过；能手工 SQL 查出指标 |
| **M2 单 Agent NL2SQL** | Week 2 | 单 Agent 图 + SQL 生成 + 只读执行 + 表格 | 30 条执行准确率 ≥ 60%；有效 SQL ≥ 95% |
| **M3 治理与权限** | Week 3 | SQL 治理 + RBAC/RLS + 审计 | 危险 SQL 拦截 100%；越权 0；审计 100% |
| **M4 RAG/上下文/记忆** | Week 4 | 混合检索 + ContextAssembler + L1/L2/L3 记忆 | Recall@5 ≥ 90%；多轮可用；上下文不爆 |
| **M5 多 Agent** | Week 5 | Planner/Orchestrator/Observer/Synthesis | 复杂问题准确率 ≥ 单 Agent +5%；无死循环 |
| **M6 发布** | Week 6 | 80 条评测 + UI + Docker + 文档 + Demo | 准确率 ≥ 85%；P95 ≤ 2.5s；一键启动 |

---

## 4. 任务拆分

### Phase 0：立项与契约（2–3 天）

| ID | 任务 | 交付 | 依赖 | 验收 |
|---|---|---|---|---|
| T0.1 | 写 PROJECT/ARCHITECTURE/API/DB 文档 | 文档 | — | 评审通过 |
| T0.2 | 定义 30 条评测问题 | `evals/suites/smoke.json` | — | 覆盖聚合/排名/趋势/join/歧义/安全 |
| T0.3 | 定义工具契约 | `tools/contracts.md` | T0.1 | 每个工具 Pydantic 入参/出参 |
| T0.4 | 定义指标清单 v1 | `semantic/metrics/*.yaml` 草案 | T0.1 | 10 个指标、口径、来源表、角色 |
| T0.5 | 确定数据源方案 | DuckDB 快照或 MySQL RO | T0.1 | 只读、可复现 |

### Phase 1：数据底座与语义层（Week 1）

| ID | 任务 | 交付 | 依赖 | 验收 |
|---|---|---|---|---|
| T1.1 | 建 OLAP 星型模型 | DuckDB DDL / Parquet | T0.5 | 表/字段/主键/关系符合 DATABASE.md |
| T1.2 | 数据同步/导入 | `app/data/build_warehouse.py` | T1.1 | 行数、空值、主键检查通过 |
| T1.3 | Schema 内省 | `schema_catalog` 同步脚本 | T1.1 | 表/列元数据完整 |
| T1.4 | 语义层 loader | `semantic/loader.py` + 校验 | T0.4 | YAML → PostgreSQL；非法配置报错 |
| T1.5 | 指标 SQL 基线 | 手工 SQL 跑通 10 个指标 | T1.1/T1.4 | 与期望结果一致 |
| T1.6 | 评测集 v1（30 条） | JSON + 期望 SQL/结果 | T0.2 | 可被 runner 读取 |

### Phase 2：单 Agent NL2SQL（Week 2）

| ID | 任务 | 交付 | 依赖 | 验收 |
|---|---|---|---|---|
| T2.1 | FastAPI 骨架 | `/health`、`/chat` SSE 空实现 | T0.1 | 接口可调；SSE 可连 |
| T2.2 | ContextAssembler v1 | 系统提示 + 指标/Schema 注入 | T1.4 | 上下文含相关指标/表 |
| T2.3 | 单 Agent 图 | assemble → retrieve → generate → execute → report | T2.1/T2.2 | 能回答 10 条简单问题 |
| T2.4 | SQL 生成 Prompt | few-shot + 指标/ Schema 约束 | T2.3 | 有效 SQL ≥ 90% |
| T2.5 | 只读执行器 v1 | DuckDB/MySQL RO 执行 | T2.3 | 超时/错误可捕获 |
| T2.6 | 评测 runner v1 | 执行准确率/有效 SQL | T1.6 | 能跑 30 条并出报告 |
| T2.7 | 失败分析 | 失败分类 + 修复 | T2.6 | 30 条准确率 ≥ 60% |

### Phase 3：SQL 治理、权限、审计（Week 3）

| ID | 任务 | 交付 | 依赖 | 验收 |
|---|---|---|---|---|
| T3.1 | SQLGlot 治理 | `sql/guard.py`：单语句/只读/AST | T2.5 | 危险 SQL 100% 拦截 |
| T3.2 | 表/列白名单 | `sql/policies.py` | T1.3/T3.1 | 越权表拒绝 |
| T3.3 | 限额/超时 | 自动 LIMIT、timeout | T3.1 | 大查询被限制 |
| T3.4 | RBAC | 角色/scope 校验 | T2.1 | 无权限 403 |
| T3.5 | RLS 注入 | 行级过滤 | T3.1/T3.4 | 越权行 0 返回 |
| T3.6 | 列脱敏 | 手机/邮箱/地址 | T3.4 | 结果脱敏 |
| T3.7 | 审计 | `query_audit` + trace | T3.1 | 每次查询/拦截有记录 |
| T3.8 | 安全测试集 | 20 条危险/越权用例 | T3.1 | 全部通过 |

### Phase 4：RAG、上下文、记忆（Week 4）

| ID | 任务 | 交付 | 依赖 | 验收 |
|---|---|---|---|---|
| T4.1 | 文档解析/切分 | 指标/术语/Schema/文档/Q-SQL | T1.4 | 结构感知切分 |
| T4.2 | 向量化/索引 | Chroma/pgvector | T4.1 | 可检索 |
| T4.3 | 混合检索 + RRF + Rerank | `rag/retrieval.py` | T4.2 | Recall@5 ≥ 85% |
| T4.4 | 引用 | `citation` 事件 | T4.3 | 回答带来源 |
| T4.5 | ContextAssembler v2 | token 预算/压缩 | T4.3 | 不超预算；关键事实保留 |
| T4.6 | 记忆 L1/L2/L3 | session/user/org | T4.1 | 多轮/偏好/组织规则生效 |
| T4.7 | 记忆审批 | candidate → approve | T4.6 | 未批准不召回 |

### Phase 5：多 Agent（Week 5）

| ID | 任务 | 交付 | 依赖 | 验收 |
|---|---|---|---|---|
| T5.1 | Planner | 任务 DAG | T2.3 | 复杂问题拆解合理 |
| T5.2 | Orchestrator | 依赖调度/并行/失败跳过 | T5.1 | 无死循环；最大步数生效 |
| T5.3 | SQL Reviewer Agent | 治理 + 风险判断 | T3.1 | 与确定性护栏一致 |
| T5.4 | Observer | 证据缺口/冲突 | T5.2 | 能指出缺口 |
| T5.5 | Synthesis | 汇总子结论 | T5.2 | 回答不矛盾 |
| T5.6 | 单 vs 多对比 | 同一评测集 | T5.5 | 准确率 +5% 或证据质量提升 |

### Phase 6：Harness、UI、部署、文档（Week 6）

| ID | 任务 | 交付 | 依赖 | 验收 |
|---|---|---|---|---|
| T6.1 | 评测集扩展 80 条 | 聚合/排名/趋势/join/口径/安全 | T3.8 | 覆盖完整 |
| T6.2 | 回归报告 | `evals/report.md` | T6.1 | 指标 + 失败分类 |
| T6.3 | 简单 UI | 对话 + SQL/表格/图表 | T2.1 | 可演示 |
| T6.4 | Docker Compose | api/postgres/redis/chroma | T6.3 | 一键启动 |
| T6.5 | README/Demo | 架构图、指标、演示脚本 | T6.4 | 5 分钟演示 |
| T6.6 | 简历材料 | 3 条 bullet + 面试追问 | T6.2 | 数字真实 |

---

## 5. 依赖关系

```mermaid
flowchart TD
    T0[Phase 0 立项/契约] --> T1[Phase 1 数据/语义层]
    T1 --> T2[Phase 2 单 Agent NL2SQL]
    T2 --> T3[Phase 3 治理/权限/审计]
    T3 --> T4[Phase 4 RAG/上下文/记忆]
    T4 --> T5[Phase 5 多 Agent]
    T5 --> T6[Phase 6 Harness/UI/部署]
    T2 --> T6
    T3 --> T6
```

关键路径：**T1 语义层 → T2 单 Agent → T3 治理 → T6 评测/发布**。  
RAG/记忆/多 Agent 是增强项，不应阻塞主链路。

---

## 6. 4 周 MVP 裁剪

如果只有 4 周：

- 保留：Phase 0、1、2、3、T6.1/T6.2/T6.3/T6.4。
- 跳过：Phase 5 多 Agent、T4.6/T4.7 记忆、T4.5 高级上下文压缩。
- 产出：单 Agent + 语义层 + SQL 治理 + RBAC/RLS + 50 条评测 + 简单 UI + Docker。
- 简历仍可写：语义层、SQL 治理、权限、评测；不写多 Agent/记忆。

---

## 7. Definition of Done

每个功能完成需同时满足：

- [ ] 代码通过 `ruff check` / `ruff format --check`
- [ ] 新增/修改有单元测试
- [ ] 涉及 SQL/权限的有安全测试
- [ ] 涉及 Agent 的有评测回归
- [ ] API/文档同步更新
- [ ] 无 PII/密钥泄漏
- [ ] 指标可复现（命令 + 版本 + 模型 + 温度）
- [ ] 失败路径有明确错误信息
- [ ] 审计/trace 可查

---

## 8. 风险与缓解

| 风险 | 概率 | 影响 | 缓解 |
|---|---|---|---|
| 语义层设计过度 | 中 | 进度慢 | 先 10 个指标，按评测失败补充 |
| SQL 准确率低 | 高 | 核心指标差 | few-shot、指标检索、Reviewer、人工分析 |
| 权限绕过 | 中 | 安全风险 | SQL 层 RLS、越权测试、只读账号 |
| 多 Agent 空转 | 中 | 复杂度高 | 单 Agent 基线；最大步数/重规划；失败案例驱动 |
| 上下文爆炸 | 中 | 成本/质量 | 预算、压缩、按需检索 |
| 数据不可复现 | 中 | 简历数字不可信 | DuckDB 快照 + 固定评测集 + 版本记录 |
| 范围蔓延 | 高 | 做不完 | 以 PROJECT.md 范围外为准；新功能先改文档 |

---

## 9. 简历指标采集

| 指标 | 采集方式 | 展示 |
|---|---|---|
| 执行准确率 | 80 条评测集，gold SQL/结果 | 82% → 91% |
| 有效 SQL 率 | 评测 runner | 95%+ |
| 危险 SQL 拦截率 | 安全用例 | 100% |
| 越权拦截率 | RBAC/RLS 用例 | 100% |
| RAG Recall@5 | 指标/文档检索 | 90%+ |
| P50/P95 | 压测/评测 | 1.2s / 2.4s |
| 审计覆盖率 | 审计用例 | 100% |

**所有数字必须能通过 README 中的命令复现。**

---

## 10. 可选扩展（非 MVP）

- ClickHouse/CDC 实时 OLAP
- Milvus 大规模向量检索
- Langfuse/OTel 可观测
- 人工确认高风险/高成本查询
- 多数据源路由
- 语音输入/多语言
- 自动周报/订阅
- 指标血缘/影响分析
- LLM-as-judge + 人工复核
- 前端图表交互/下钻

---

## 11. 每周节奏建议

- **周一**：确认本周目标、评测基线、风险。
- **周二–周四**：实现 + 单测 + 集成测试。
- **周五**：跑评测、写失败分析、更新文档、演示。
- **周末**：不加班；用于补文档/整理简历素材（可选）。

> 保持“每周一个可演示闭环”，避免最后两周集中集成。
