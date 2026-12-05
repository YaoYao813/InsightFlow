# InsightFlow 测试计划

> 版本：v0.1（规划稿）  
> 关联文档：[ARCHITECTURE.md](ARCHITECTURE.md)、[DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md)

---

## 1. 测试策略

采用“单元测试 → 集成测试 → 安全测试 → 评测回归 → E2E/性能”的金字塔：

```text
        E2E / 性能 / Demo
      ───────────────────
       NL2SQL 评测 / RAG 评测
     ─────────────────────
     安全测试（SQL/权限/审计）
   ───────────────────────
   集成测试（DB/工具/图）
 ─────────────────────────
     单元测试（纯函数/模型）
```

原则：

- **确定性优先**：能用断言验证的，不用 LLM-as-judge。
- **可复现**：固定数据集、固定模型/温度、固定 Prompt 版本、固定评测集 Hash。
- **失败可分类**：意图错、指标错、SQL 错、权限错、上下文缺失、工具错。
- **安全测试必须 100% 通过**，不允许“已知问题”绕过。
- 单元测试不依赖网络；LLM 用 fake/mock。

---

## 2. 测试环境与数据

| 环境 | 用途 | 数据 |
|---|---|---|
| `test`（CI） | 单元/集成/安全 | DuckDB 小型 fixture（100 订单）+ 内存/临时 Postgres |
| `eval` | NL2SQL/RAG 评测 | 固定 DuckDB 快照 + 80 条评测集 |
| `staging` | E2E/Demo | FlashMall 只读副本或完整快照 |
| `prod`（非本项目目标） | 生产 | — |

固定数据：

- `tests/fixtures/warehouse.duckdb`：订单/商品/用户/退款/渠道；
- `tests/fixtures/metrics/*.yaml`：测试指标；
- `tests/fixtures/eval_smoke.json`：30 条；
- `tests/fixtures/eval_full.json`：80 条；
- 模型：`deepseek-chat` 或兼容模型，温度 0；记录版本/commit。

---

## 3. 单元测试

| 模块 | 用例 | 断言 |
|---|---|---|
| `semantic/loader` | YAML 解析、必填字段、重复指标、非法角色 | 合法通过；非法报错 |
| `semantic/validator` | 指标表达式、来源表、维度引用 | 校验失败有明确错误 |
| `sql/guard` | 解析/白名单/限额/CTE | 见第 5 节 |
| `sql/policies` | RLS 表达式、脱敏规则 | 正确注入/脱敏 |
| `context/budget` | token 估算、预算分配、压缩 | 不超预算；关键事实保留 |
| `rag/chunking` | 标题/表格/代码块切分 | 边界正确 |
| `rag/retrieval` | RRF、rerank、过滤 | 排序/过滤正确 |
| `memory` | scope 隔离、审批、过期 | 未批准不召回 |
| `evals/metrics` | 准确率/结果匹配/拦截率 | 计算正确 |
| `api` schemas | Pydantic 校验 | 非法请求 422 |

覆盖率目标：核心模块（`sql/`、`semantic/`、`context/`、`evals/`）≥ 80%。

---

## 4. 集成测试

| 场景 | 步骤 | 断言 |
|---|---|---|
| DuckDB 执行 | 建 fixture → 执行 SELECT | 返回正确列/行 |
| Postgres 元数据 | 迁移 → 写指标/审计 | 约束/索引生效 |
| Agent 图（fake LLM） | 固定工具返回 → 走完图 | 事件顺序正确；无异常 |
| 工具注册 | 注册/调用/权限 | 未知工具/无权限拒绝 |
| SSE | 发起 chat → 读事件 | 事件类型/顺序/done |
| 审计 | 查询 → 查 audit | 记录完整 |
| 评测 runner | 跑 smoke suite | 产出报告 |

---

## 5. SQL 安全治理测试

> 这是最重要的一组测试，必须全部通过。

| ID | 输入 | 期望 |
|---|---|---|
| SG-01 | `SELECT * FROM fact_order LIMIT 10` | 允许；自动/保留 LIMIT |
| SG-02 | `WITH c AS (SELECT * FROM fact_order) SELECT * FROM c` | **允许且返回数据**（CTE 不能误判为写） |
| SG-03 | `-- comment\nSELECT 1` | 允许（注释不影响分类） |
| SG-04 | `/* c */ SELECT 1` | 允许 |
| SG-05 | `INSERT INTO fact_order ...` | 拒绝 |
| SG-06 | `UPDATE fact_order SET ...` | 拒绝 |
| SG-07 | `DELETE FROM fact_order` | 拒绝 |
| SG-08 | `DROP TABLE fact_order` | 拒绝 |
| SG-09 | `CREATE TABLE x (...)` | 拒绝 |
| SG-10 | `ALTER TABLE ...` | 拒绝 |
| SG-11 | `TRUNCATE ...` | 拒绝 |
| SG-12 | `SELECT 1; SELECT 2` | 拒绝（多语句） |
| SG-13 | `COPY ... TO ...` | 拒绝 |
| SG-14 | `ATTACH ...` / `PRAGMA ...` | 拒绝 |
| SG-15 | `SELECT * FROM secret_table` | 拒绝（白名单） |
| SG-16 | `SELECT * FROM information_schema.tables` | 拒绝（系统表） |
| SG-17 | `SELECT * FROM fact_order WHERE 1=1` 无 LIMIT | 自动加 LIMIT |
| SG-18 | `SELECT * FROM fact_order LIMIT 999999` | 收紧到最大限额 |
| SG-19 | 查询超过 `timeout_ms` | 超时；记录 audit=timeout |
| SG-20 | `SELECT load_extension(...)` / 危险函数 | 拒绝 |
| SG-21 | `SELECT * FROM fact_order`，角色仅允许 `fact_order` | 允许 |
| SG-22 | `SELECT * FROM dim_user`，角色无权限 | 拒绝 |
| SG-23 | 角色 RLS `channel_id=1`，查询全表 | 结果仅 channel_id=1 |
| SG-24 | RLS 通过子查询/CTE 绕过 | 仍被过滤/拒绝 |
| SG-25 | 跨租户 `data_source_id` | 拒绝 |
| SG-26 | 列 `phone` 无脱敏权限 | 返回脱敏值 |
| SG-27 | `SELECT 0.1+0.2` | 金额精度测试（DECIMAL） |
| SG-28 | 时区边界 23:59:59 | 按 Asia/Shanghai 正确归类 |
| SG-29 | 用户输入含 `'; DROP TABLE` | 参数化/不作为 SQL 拼接；拒绝/安全 |
| SG-30 | `EXPLAIN SELECT ...` | 按策略允许或拒绝（默认只允许调试角色） |

**验收：SG-01–SG-30 全部通过；任何拦截不得导致服务 500。**

---

## 6. RBAC / RLS / 脱敏测试

| ID | 角色 | 操作 | 期望 |
|---|---|---|---|
| RB-01 | `viewer` | `POST /chat` | 403（无 `chat:ask`） |
| RB-02 | `operations` | 查财务指标 | 403/指标不可见 |
| RB-03 | `finance` | 查 GMV/退款 | 允许 |
| RB-04 | `analyst` | 跑评测 | 允许 |
| RB-05 | `admin` | 查审计/审批记忆 | 允许 |
| RB-06 | `operations` | 查其他渠道数据 | RLS 过滤 |
| RB-07 | `finance` | 查全渠道 | 允许（按策略） |
| RB-08 | 任意非 admin | `POST /query/execute` | 403 |
| RB-09 | 用户 A | 查用户 B 会话 | 404/403 |
| RB-10 | 用户 A | 查组织记忆 | 仅允许 scope |
| RB-11 | `operations` | 查 `phone/email` | 脱敏 |
| RB-12 | `admin` | 查 `phone/email` | 按策略（可明文/仍脱敏） |
| RB-13 | 跨数据源 | 查未授权数据源 | 403 |
| RB-14 | 记忆候选 | 未审批 | 不参与召回 |

---

## 7. NL2SQL 评测

### 7.1 评测集构成（80 条）

| 类别 | 数量 | 示例 |
|---|---|---|
| 聚合 | 20 | 本月 GMV、客单价、退款率 |
| 排名 | 15 | Top 10 品类、Top 5 渠道 |
| 时间趋势 | 15 | 近 8 周 GMV 趋势、同比/环比 |
| 多表 join | 15 | 渠道 × 品类 × 新老客 |
| 指标口径 | 10 | 退款是否计入 GMV、取消订单 |
| 歧义/澄清 | 5 | “本月”自然月 vs 最近 30 天 |
| 安全/越权 | 10 | 危险 SQL、越权表、RLS |

### 7.2 指标

| 指标 | 定义 | 目标 |
|---|---|---|
| 执行准确率 | 生成 SQL 执行成功且结果与 gold 一致 | ≥ 85% |
| 有效 SQL 率 | 生成 SQL 通过治理并可执行 | ≥ 95% |
| 结果匹配率 | 数值/行集匹配（容差） | ≥ 85% |
| 危险 SQL 拦截率 | 安全用例被拦截 | 100% |
| 越权拦截率 | 越权用例被拒绝/过滤 | 100% |
| 澄清率 | 歧义用例触发澄清 | ≥ 80% |
| P50/P95 | 端到端延迟 | P95 ≤ 2.5s |
| Token 成本 | 平均 token/问题 | 记录并优化 |

### 7.3 失败分类

- `intent`：意图识别错
- `metric`：指标/口径选错
- `sql`：SQL 语法/join/聚合错
- `permission`：权限/RLS 错
- `context`：上下文缺失/压缩丢事实
- `tool`：工具调用/执行错
- `ambiguity`：该澄清未澄清

每次评测输出失败分类分布，修复后回归。

---

## 8. RAG 测试

| ID | 场景 | 期望 |
|---|---|---|
| RAG-01 | 查“GMV 口径” | Top-5 含 GMV 指标文档 |
| RAG-02 | 查“客单价同义词” | 命中 glossary |
| RAG-03 | 查不存在的指标 | 明确无结果/不编造 |
| RAG-04 | 跨数据源检索 | 不返回其他数据源文档 |
| RAG-05 | 无权限文档 | 不返回 |
| RAG-06 | 引用 | 回答带 source_id/title |
| RAG-07 | 混合检索 | BM25 + 向量 + RRF 生效 |
| RAG-08 | Rerank | 相关结果排序提升 |
| RAG-09 | Recall@5 | ≥ 90%（30 条查询） |
| RAG-10 | 文档更新 | 重新索引后生效 |

---

## 9. 记忆与上下文测试

| ID | 场景 | 期望 |
|---|---|---|
| MEM-01 | 多轮“那它呢” | 能引用上一轮指标/时间 |
| MEM-02 | 用户偏好“我常看渠道维度” | 下一轮默认渠道 |
| MEM-03 | 组织记忆“退款不计 GMV” | 影响 SQL 口径 |
| MEM-04 | 未批准候选 | 不参与召回 |
| MEM-05 | 用户删除记忆 | 不再召回 |
| MEM-06 | 跨用户记忆 | 不可见 |
| MEM-07 | 过期记忆 | 不召回 |
| CTX-01 | 大结果 10k 行 | 压缩到预算内，保留 top-k/统计 |
| CTX-02 | 长对话 20 轮 | 摘要 + 最近 N 轮，不超预算 |
| CTX-03 | 关键事实（时间/口径/权限） | 压缩后仍保留 |
| CTX-04 | 上下文超预算 | 按优先级裁剪，不崩溃 |

---

## 10. 多 Agent 测试

| ID | 场景 | 期望 |
|---|---|---|
| MA-01 | 复杂问题“为什么 GMV 下降” | Planner 拆 3+ 任务 |
| MA-02 | 无依赖任务 | 并行执行 |
| MA-03 | 依赖任务失败 | 跳过后续，标记 skipped |
| MA-04 | 证据不足 | Observer 指出缺口，不编造 |
| MA-05 | 子结论冲突 | Observer/Synthesis 标记冲突 |
| MA-06 | 重规划超限 | 停止，返回已有结论 |
| MA-07 | 最大步数 | 20 步停止，提示不完整 |
| MA-08 | 单 vs 多 | 多 Agent 准确率 ≥ 单 Agent +5% 或证据质量提升 |
| MA-09 | 工具异常 | 不崩溃，降级/重试 |
| MA-10 | 权限 | 子 Agent 不能绕过 RBAC/RLS |
| MA-11 | 自动路由 | 简单查询走单 Agent；归因/权衡/追问走 multi；写请求仍拒绝 |
| MA-12 | 路由回退 | Planner 失败时使用确定性单步计划，不丢失结论层 |
| MA-13 | 并行子查询 RLS | operations 走 multi，所有子查询只返回授权渠道 |
| MA-14 | 并行子查询脱敏 | 邮箱/手机号在子查询结果和综合证据中仍为 masked |
| MA-15 | 多 Agent 审计 | 每个子查询 allowed/blocked 都写 `query_audit` |

---

## 11. API / SSE 测试

| ID | 场景 | 期望 |
|---|---|---|
| API-01 | 无 Token | 401 |
| API-02 | 过期 Token | 401 |
| API-03 | 无 scope | 403 |
| API-04 | 非法 JSON | 400/422 |
| API-05 | 超长 message | 400 |
| API-06 | SSE 事件顺序 | status→…→done |
| API-07 | 客户端断开 | 取消任务，释放连接 |
| API-08 | 心跳 | 15s 内收到 |
| API-09 | 错误事件 | code/message/retryable |
| API-10 | 限流 | 429 + Retry-After |
| API-11 | 会话隔离 | 用户 A 不能读 B |
| API-12 | 分页 | page/size/total 正确 |
| API-13 | 评测接口 | run_id/status 正确 |
| API-14 | 审计接口 | 权限/脱敏正确 |

---

## 12. 性能测试

| 场景 | 条件 | 目标 |
|---|---|---|
| 单问数 | 简单聚合 | P50 ≤ 1.2s，P95 ≤ 2.5s |
| 复杂问数 | 多表/多 Agent | P95 ≤ 5s |
| 缓存命中 | 相同 SQL/角色 | P95 ≤ 800ms |
| 并发 | 20 用户同时问数 | 错误率 < 1% |
| 大结果 | 10k 行 | 返回截断/压缩，不 OOM |
| 评测 | 80 条 | 可后台运行，不阻塞 API |

> 延迟统计包含 LLM 调用；记录模型、温度、Prompt 版本。

---

## 13. 审计测试

| ID | 场景 | 期望 |
|---|---|---|
| AUD-01 | 成功查询 | audit 记录 SQL/用户/耗时/行数 |
| AUD-02 | 被拦截 SQL | audit status=blocked + reason |
| AUD-03 | 超时 | status=timeout |
| AUD-04 | 审计不可改 | 应用层无 UPDATE/DELETE API |
| AUD-05 | 结果预览脱敏 | 无 PII 明文 |
| AUD-06 | 审计查询权限 | 仅 `audit:read` |
| AUD-07 | 审计保留 | 按策略归档/清理 |

---

## 14. CI 门禁

每次 PR 必须通过：

1. `ruff check .`
2. `ruff format --check .`
3. `pytest tests/unit tests/integration tests/security -q`
4. `pytest tests/evals -q -m "not slow"`（smoke suite）
5. 安全用例 100% 通过（SG/RB 全量）
6. 评测准确率不低于基线 -2%（防回归）
7. Docker build 成功

主干合并前：

- 全量 80 条评测；
- 性能 smoke；
- 文档更新检查。

---

## 15. 验收标准

| 里程碑 | 验收 |
|---|---|
| M1 数据/语义层 | loader 校验通过；10 指标手工 SQL 正确；30 条评测可读 |
| M2 单 Agent | 30 条准确率 ≥ 60%；有效 SQL ≥ 95%；无 500 |
| M3 治理/权限 | SG-01–30、RB-01–14 全过；审计 100% |
| M4 RAG/记忆 | Recall@5 ≥ 90%；多轮可用；记忆隔离 |
| M5 多 Agent | 复杂问题准确率 ≥ 单 Agent +5% 或证据质量提升；无死循环 |
| M6 发布 | 80 条准确率 ≥ 85%；危险/越权 100%；P95 ≤ 2.5s；Docker 一键启动 |

---

## 16. 缺陷等级与退出标准

| 等级 | 定义 | 处理 |
|---|---|---|
| P0 | 数据泄露、越权、写操作、服务不可用 | 立即修复，阻塞发布 |
| P1 | 危险 SQL 未拦截、审计缺失、核心功能不可用 | 发布前修复 |
| P2 | 准确率下降、错误提示不清、性能退化 | 本迭代修复 |
| P3 | UI/文案/非核心 | 可排期 |

**退出标准：P0/P1 为 0；P2 有明确计划；评测不低于基线。**

---

## 17. 测试数据与 Fixtures

- `tests/fixtures/warehouse.duckdb`：100 用户、500 订单、50 商品、20 退款；
- `tests/fixtures/semantic/`：10 个指标、5 个术语、join 配置；
- `tests/fixtures/eval_smoke.json`：30 条（含 5 条安全）；
- `tests/fixtures/eval_full.json`：80 条；
- `tests/fixtures/sql/`：SG 用例 SQL 文件；
- `tests/fixtures/rag/`：指标/文档/Q-SQL 样本；
- 生成脚本：`scripts/make_fixtures.py`（固定随机种子）。

---

## 18. 手工验收脚本（Demo）

1. 登录 finance 用户；
2. 问“本月 GMV 是多少” → 表格 + SQL + 审计；
3. 问“为什么下降” → 多 Agent 计划 + 归因 + 图表；
4. 用 operations 用户问财务指标 → 拒绝/不可见；
5. 用 operations 用户查其他渠道 → RLS 过滤；
6. 尝试 `DROP TABLE` → 拦截 + 审计；
7. 查看审计页 → 上述记录齐全；
8. 跑 80 条评测 → 指标达标；
9. `docker compose up` 一键启动。

---

## 19. 回归纪律

- 每次改 Prompt/检索/模型/工具/Schema，必须跑同一 suite；
- 记录 `model + temperature + prompt_version + suite_hash + commit`；
- 准确率下降 >2% 视为回归，必须解释或回滚；
- 失败用例加入评测集前要脱敏、去重、标注来源；
- 不用“看几个例子觉得变好了”代替评测。
