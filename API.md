# InsightFlow API 设计

> 版本：v0.1（规划稿）  
> Base URL：`/api/v1`  
> 关联文档：[ARCHITECTURE.md](ARCHITECTURE.md)、[DATABASE.md](DATABASE.md)

---

## 1. 通用约定

### 1.1 协议与格式

- HTTPS / JSON；流式接口使用 `text/event-stream`（SSE）。
- 字符集 UTF-8。
- 时间：ISO 8601，带时区；业务日期默认 `Asia/Shanghai`。
- 金额：字符串或 number，服务端使用 `DECIMAL(18,2)`；API 建议返回字符串避免浮点误差。
- ID：UUID v4 字符串。
- 分页：`page`（从 1 开始）、`size`（默认 20，最大 100）。

### 1.2 认证

- 默认：`Authorization: Bearer <JWT>`。
- 可选：Cookie + CSRF（企业 SSO 场景）。
- JWT claims：`sub`（user_id）、`roles`、`scopes`、`exp`、`iss`。
- 所有接口默认需要认证，`/health`、`/ready`、`/auth/login` 除外。

### 1.3 权限 scope

| scope | 说明 |
|---|---|
| `chat:ask` | 发起问数 |
| `metric:read` | 查看指标/术语 |
| `schema:read` | 查看表/字段元数据 |
| `audit:read` | 查看查询审计 |
| `eval:run` | 运行/查看评测 |
| `memory:approve` | 审批记忆 |
| `admin:*` | 管理数据源/角色/重载语义层 |

### 1.4 统一响应封套（非 SSE）

成功：

```json
{
  "code": 0,
  "message": "ok",
  "data": {},
  "request_id": "req_01J..."
}
```

失败：

```json
{
  "code": 2001,
  "message": "SQL validation failed: table 'secret_table' is not allowed",
  "data": null,
  "request_id": "req_01J..."
}
```

### 1.5 错误码

| code | HTTP | 含义 |
|---|---|---|
| 0 | 200 | 成功 |
| 1001 | 400 | 参数错误 |
| 1002 | 401 | 未认证/Token 失效 |
| 1003 | 403 | 无权限 |
| 1004 | 404 | 资源不存在 |
| 1005 | 429 | 触发限流 |
| 2001 | 400 | SQL 校验失败 |
| 2002 | 400 | SQL 执行失败 |
| 2003 | 504 | 查询超时 |
| 2004 | 400 | 超过行数限制 |
| 3001 | 502 | LLM 调用失败 |
| 3002 | 502 | 工具调用失败 |
| 4001 | 400 | 评测配置/执行错误 |
| 5000 | 500 | 内部错误 |

### 1.6 限流

- 每用户：`chat` 10 次/分钟；`eval` 2 次/分钟；`query/execute` 5 次/分钟。
- 超限返回 `429` + `Retry-After`。
- Phase 3.1 已实现固定窗口限流：Redis 原子脚本；无 Redis 时使用进程内限流。按 `user_id + endpoint` 计数。

### 1.7 幂等

- 评测运行、记忆审批支持 `Idempotency-Key`。
- 同一 key + 同一用户，24h 内返回首次结果。

---

## 2. 认证接口

### `POST /api/v1/auth/login`

本地账号登录（生产可替换为 SSO）。

请求：

```json
{"username": "alice", "password": "******"}
```

响应：

```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "access_token": "eyJ...",
    "token_type": "bearer",
    "expires_in": 3600,
    "user": {
      "id": "6f1c...",
      "username": "alice",
      "display_name": "Alice",
      "roles": ["finance"],
      "scopes": ["chat:ask", "metric:read", "schema:read", "audit:read"]
    }
  }
}
```

### `GET /api/v1/auth/me`

返回当前用户、角色、scopes、可访问数据源。

```json
{
  "code": 0,
  "data": {
    "id": "6f1c...",
    "username": "alice",
    "roles": ["finance"],
    "scopes": ["chat:ask", "metric:read", "schema:read", "audit:read"],
    "data_sources": ["flashmall_ro"]
  }
}
```

---

## 3. 对话接口

### `POST /api/v1/chat`（SSE）

发起一次问数请求。返回 `text/event-stream`。

请求：

```json
{
  "message": "为什么本月 GMV 下降 12%？拆到渠道、品类、新老客和退款。",
  "conversation_id": "0d6f...",
  "data_source": "flashmall_ro",
  "metadata": {
    "timezone": "Asia/Shanghai",
    "locale": "zh-CN"
  }
}
```

字段：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `message` | string | 是 | 用户问题，1–2000 字符 |
| `conversation_id` | string | 否 | 为空则新建会话 |
| `data_source` | string | 否 | 默认用户默认数据源 |
| `metadata` | object | 否 | 时区、语言、前端信息 |

SSE 事件：

#### `status`

```text
event: status
data: {"stage":"planning","message":"正在分析问题","step":1}
```

`stage` 枚举：`planning`、`retrieving`、`generating_sql`、`reviewing_sql`、`executing`、`analyzing`、`reporting`、`clarifying`。

#### `plan`

```text
event: plan
data: {
  "tasks": [
    {"id":"t1","title":"检索 GMV/渠道/品类指标","status":"pending"},
    {"id":"t2","title":"对比近 8 周渠道 GMV","status":"pending"},
    {"id":"t3","title":"拆解退款率与客单价","status":"pending"}
  ]
}
```

#### `tool_call`

```text
event: tool_call
data: {
  "tool": "semantic_search",
  "args": {"query":"GMV 渠道 品类 退款", "top_k": 8},
  "status": "completed",
  "latency_ms": 42
}
```

#### `sql`

```text
event: sql
data: {
  "sql": "SELECT d.channel_name, SUM(o.pay_amount) AS gmv ...",
  "sql_pretty": "SELECT\n  d.channel_name,\n  SUM(o.pay_amount) AS gmv\nFROM ...",
  "validated": true,
  "tables": ["fact_order", "dim_channel", "dim_date"],
  "limit_applied": 1000
}
```

`sql_pretty` 仅用于展示；执行和审计仍使用 `sql`（治理后的规范化 SQL）。

#### `table`

```text
event: table
data: {
  "columns": [
    {"name":"channel_name","type":"string"},
    {"name":"gmv","type":"decimal"}
  ],
  "rows": [
    ["自然流量","128000.00"],
    ["广告","96000.00"]
  ],
  "row_count": 5,
  "truncated": false
}
```

#### `chart`

```text
event: chart
data: {
  "chart_type": "bar",
  "title": "本月各渠道 GMV",
  "spec": {"data":[{"type":"bar","x":["自然流量","广告"],"y":[128000,96000]}]}
}
```

#### `citation`

```text
event: citation
data: {
  "source_type": "metric",
  "source_id": "gmv",
  "title": "GMV 口径",
  "snippet": "GMV = SUM(pay_amount)，按下单时间统计，排除取消订单"
}
```

#### `message`

```text
event: message
data: {"content":"本月 GMV 下降主要来自广告渠道（-18%），其中新客客单价下降 9%..."}
```

#### `clarify`

```text
event: clarify
data: {
  "question": "你说的“本月”是指自然月还是最近 30 天？",
  "options": ["自然月", "最近 30 天"]
}
```

#### `refusal`

```text
event: refusal
data: {
  "reason": "没有找到与这个问题相关的指标、表或业务文档依据，无法生成可信的只读查询。",
  "suggestions": ["请说明要看的指标", "数据覆盖 2025 年"]
}
```

拒答与澄清、空结果是不同状态：`clarify` 需要用户补充，`refused` 表示超出可回答范围，执行成功但 0 行仍是正常回答。

#### `error`

```text
event: error
data: {
  "code": 2001,
  "message": "SQL 被安全策略拦截：表 'user_secret' 不在白名单",
  "retryable": false
}
```

#### `done`

```text
event: done
data: {
  "conversation_id": "0d6f...",
  "request_id": "req_01J...",
  "run_id": "5a2e...",
  "latency_ms": 1820,
  "status": "success",
  "stage_timings": {
    "context": 80,
    "intent_llm": 420,
    "sql_llm": 1100,
    "guard": 5,
    "execute": 90,
    "total": 1820
  }
}
```

`stage_timings` 是 Phase 4C 新增的可观测字段；未经过的节点不会出现。

> Phase 3：工具执行前按角色注入 RLS，并按列策略改写脱敏表达式；`query_audit` 记录改写后的 SQL。
> Phase 4A：上下文加入 BM25 检索证据、L1 会话历史与 L2/L3 记忆；证据不足时返回 `refusal`。

**SSE 规则：**

- 每个事件有 `event:` 和 `data:`；服务端每 15s 发送 `: heartbeat`。
- 事件顺序：`status* → plan? → tool_call* → sql? → table? → chart? → citation* → message? → done|error`。
- 客户端断开后，服务端应取消未完成的任务（协作取消）。
- 同一 `request_id` 重连可用 `Last-Event-ID`（可选实现）。

### `GET /api/v1/runs/{run_id}/export`

导出一次已完成运行的结果。需要 `chat:ask`；只能导出自己的运行，`admin` 可导出任意运行。

查询参数：

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `format` | `xlsx` \| `pdf` | `xlsx` | 导出格式 |

响应：

- `200`：`application/vnd.openxmlformats-officedocument.spreadsheetml.sheet` 或 `application/pdf`，带 `Content-Disposition: attachment`。
- `400`：运行没有可导出的表格结果（澄清/拒答/失败/旧数据）。
- `403`：不是运行所有者且不是 admin。
- `404`：运行不存在。

说明：

- 报告由运行结束时保存的 `agent_run.result_snapshot` 确定性渲染；**不重新执行 SQL，不调用 LLM**。
- 图表选择是确定性的：单值 → stat，时间维度 → 折线，类目维度 → 降序条形，负值/无值 → 仅表格。
- XLSX 含摘要、数据、图表、SQL、引用工作表；PDF 含摘要、图表、数据明细和依据。
- 快照最多保存 `QUERY_MAX_ROWS` 行（默认 1000）。多 Agent 运行导出主结果表（行数最多的成功子查询）。
- 导出响应带 `Cache-Control: no-store`。

### `POST /api/v1/chat/{conversation_id}/resume`

用于人工澄清/确认后恢复（如果启用了 `interrupt`）。

请求：

```json
{
  "run_id": "5a2e...",
  "decision": {
    "type": "clarify",
    "answer": "自然月"
  }
}
```

响应同 SSE 流；或返回 `202` + 继续通过 `GET /chat/{conversation_id}/stream` 订阅（实现可选）。

### `GET /api/v1/conversations`

查询当前用户会话。

Query：`page`、`size`、`status`。

响应：

```json
{
  "code": 0,
  "data": {
    "items": [
      {
        "id": "0d6f...",
        "title": "为什么本月 GMV 下降 12%",
        "last_message_at": "2026-11-26T10:12:00+08:00",
        "status": "active"
      }
    ],
    "page": 1,
    "size": 20,
    "total": 1
  }
}
```

### `GET /api/v1/conversations/{id}`

返回会话详情和消息列表（分页）。

```json
{
  "code": 0,
  "data": {
    "id": "0d6f...",
    "title": "为什么本月 GMV 下降 12%",
    "messages": [
      {"id":"...","role":"user","content":"...","created_at":"..."},
      {"id":"...","role":"assistant","content":"...","created_at":"..."}
    ]
  }
}
```

### `DELETE /api/v1/conversations/{id}`

软删除/归档当前用户会话；返回 204 或 `{"code":0}`。

---

## 4. 语义层与元数据接口

### `GET /api/v1/metrics`

> Phase 3：仅返回当前角色可访问的指标（按 `metric_definition.access_roles` 过滤）；无权指标在详情接口返回 403。

Query：`q`（搜索）、`status`（approved/draft）、`page`、`size`。

响应：

```json
{
  "code": 0,
  "data": {
    "items": [
      {
        "name": "gmv",
        "display_name": "GMV",
        "description": "成交总额，按下单时间统计，排除取消/退款",
        "source_table": "fact_order",
        "owner": "finance",
        "status": "approved",
        "dimensions": ["date", "channel", "category", "region"]
      }
    ],
    "page": 1,
    "size": 20,
    "total": 1
  }
}
```

### `GET /api/v1/metrics/{name}`

返回指标定义、SQL 表达式、维度、口径、权限。

```json
{
  "code": 0,
  "data": {
    "name": "gmv",
    "display_name": "GMV",
    "description": "成交总额，按下单时间统计，排除取消/退款",
    "sql_expression": "SUM(pay_amount)",
    "source_table": "fact_order",
    "default_time_column": "order_date_key",
    "dimensions": [
      {"name":"channel","column_ref":"dim_channel.channel_name"},
      {"name":"category","column_ref":"dim_product.category_name"}
    ],
    "access_roles": ["finance","admin"]
  }
}
```

### `GET /api/v1/glossary`

Query：`q`。返回术语、同义词、定义。

### `GET /api/v1/schema/tables`

Query：`data_source`、`q`、`page`、`size`。返回表元数据（只返回有权限的表）。

### `GET /api/v1/schema/tables/{table}`

返回字段、类型、主外键、描述、PII 标记、是否允许。

---

## 5. 查询接口（管理员/调试）

> 普通用户通过 `/chat` 问数；以下接口仅用于调试/管理，仍走 SQL 治理与审计。

### `POST /api/v1/query/validate`

请求：

```json
{
  "sql": "SELECT channel_name, SUM(pay_amount) FROM fact_order ...",
  "data_source": "flashmall_ro"
}
```

响应：

```json
{
  "code": 0,
  "data": {
    "valid": true,
    "normalized_sql": "SELECT ... LIMIT 1000",
    "tables": ["fact_order","dim_channel"],
    "columns": ["channel_name","sum"],
    "limit_applied": 1000,
    "warnings": []
  }
}
```

失败：

```json
{
  "code": 2001,
  "message": "SQL validation failed: only SELECT/WITH is allowed",
  "data": {"valid": false, "reason": "only SELECT/WITH is allowed"}
}
```

### `POST /api/v1/query/execute`

请求：

```json
{
  "sql": "SELECT ...",
  "data_source": "flashmall_ro",
  "max_rows": 1000,
  "timeout_ms": 30000
}
```

响应：

```json
{
  "code": 0,
  "data": {
    "audit_id": "a1b2...",
    "columns": [{"name":"channel_name","type":"string"}],
    "rows": [["自然流量",128000.0]],
    "row_count": 1,
    "truncated": false,
    "latency_ms": 312
  }
}
```

权限：仅 `admin:*`；普通角色只能通过 Agent。

---

## 6. 审计接口

### `GET /api/v1/audit/queries`

> Phase 3 已实现；需要 `audit:read`。返回的 `sql_text` 是应用 RLS/脱敏后的实际执行 SQL。

Query：`user_id`、`status`（allowed/blocked/error/timeout）、`from`、`to`、`page`、`size`。

响应：

```json
{
  "code": 0,
  "data": {
    "items": [
      {
        "id": "a1b2...",
        "user_id": "6f1c...",
        "username": "alice",
        "question": "本月 GMV",
        "sql_text": "SELECT ...",
        "tables": ["fact_order"],
        "row_count": 5,
        "latency_ms": 312,
        "status": "allowed",
        "block_reason": null,
        "created_at": "2026-11-26T10:12:03+08:00"
      }
    ],
    "page": 1,
    "size": 20,
    "total": 1
  }
}
```

### `GET /api/v1/audit/queries/{id}`

返回完整审计详情（SQL、结果预览、trace、拦截原因）。结果预览按权限脱敏。

---

## 7. 评测接口

### `GET /api/v1/evals/suites`

返回评测集列表、用例数、版本。

### `POST /api/v1/evals/runs`

请求：

```json
{
  "suite_id": "smoke",
  "model": "deepseek-chat",
  "prompt_version": "v1",
  "top_k": 8,
  "run_judge": false
}
```

响应：

```json
{
  "code": 0,
  "data": {
    "run_id": "e1f2...",
    "status": "queued"
  }
}
```

### `GET /api/v1/evals/runs/{run_id}`

返回状态、进度、指标摘要。

```json
{
  "code": 0,
  "data": {
    "run_id": "e1f2...",
    "status": "passed",
    "total_cases": 80,
    "passed_cases": 71,
    "metrics": {
      "execution_accuracy": 0.8875,
      "valid_sql_rate": 0.975,
      "blocked_sql_rate": 1.0,
      "avg_latency_ms": 1420,
      "p95_latency_ms": 2380
    }
  }
}
```

### `GET /api/v1/evals/runs/{run_id}/results`

分页返回逐题结果：问题、生成 SQL、是否执行成功、结果是否匹配、失败分类、trace。

---

## 8. 记忆接口

> Phase 4A 已实现 L2/L3 记忆读取、候选审批/拒绝与用户撤销；候选未审批前不参与召回。

### `GET /api/v1/memories`

Query：`scope`（user/org/global）、`type`、`status`、`page`、`size`。

### `GET /api/v1/memories/candidates`

Query：`status`（pending/approved/rejected）。需要 `memory:approve`。

### `POST /api/v1/memories/candidates/{id}/approve`

需要 `memory:approve`。可将候选写入 `memory_item` 并向量化。

```json
{"code": 0, "data": {"memory_id": "m1..."}}
```

### `POST /api/v1/memories/candidates/{id}/reject`

需要 `memory:approve`。标记拒绝，不进入召回。

### `DELETE /api/v1/memories/{id}`

用户可删除自己的 user scope 记忆；管理员可删除 org/global；软删除/撤销。

---

## 9. 反馈接口

### `POST /api/v1/feedback`

```json
{
  "message_id": "msg_...",
  "rating": 5,
  "comment": "归因很清楚"
}
```

用于后续 bad case 分析和评测集扩充。

---

## 10. 健康检查

### `GET /health`

```json
{"status": "ok", "service": "insightflow", "version": "0.1.0"}
```

### `GET /ready`

检查 PostgreSQL、Redis、OLAP、向量库、LLM 配置。

```json
{
  "status": "ready",
  "checks": {
    "postgres": "ok",
    "redis": "ok",
    "olap": "ok",
    "vector": "ok",
    "llm": "ok"
  }
}
```

---

## 11. 管理接口（可选）

### `POST /api/v1/admin/semantic/reload`

重新加载 `semantic/*.yaml` 并校验，需要 `admin:*`。

### `POST /api/v1/admin/datasources/{id}/sync-schema`

重新内省数据源 schema，更新 `table_catalog`/`column_catalog`。

### `GET /api/v1/admin/traces/{run_id}`

返回 Agent 运行轨迹（tool calls、SQL、耗时、错误）。用于调试，不返回 PII。

---

## 12. 示例：一次完整问数

请求：

```http
POST /api/v1/chat
Authorization: Bearer <jwt>
Content-Type: application/json

{
  "message": "为什么本月 GMV 下降 12%？拆到渠道、品类、新老客和退款。",
  "conversation_id": null,
  "data_source": "flashmall_ro"
}
```

SSE 响应（简化）：

```text
event: status
data: {"stage":"planning","message":"正在分析问题"}

event: plan
data: {"tasks":[{"id":"t1","title":"检索 GMV/渠道/品类/退款指标"},{"id":"t2","title":"对比近 8 周渠道 GMV"},{"id":"t3","title":"拆解新老客与退款"}]}

event: tool_call
data: {"tool":"semantic_search","args":{"query":"GMV 渠道 品类 退款"},"status":"completed"}

event: sql
data: {"sql":"SELECT ...","validated":true,"tables":["fact_order","dim_channel"]}

event: table
data: {"columns":[{"name":"channel_name","type":"string"},{"name":"gmv","type":"decimal"}],"rows":[["自然流量","128000.00"],["广告","96000.00"]],"row_count":2,"truncated":false}

event: chart
data: {"chart_type":"bar","title":"本月各渠道 GMV","spec":{...}}

event: citation
data: {"source_type":"metric","source_id":"gmv","title":"GMV 口径","snippet":"GMV = SUM(pay_amount)，排除取消订单"}

event: message
data: {"content":"本月 GMV 下降主要来自广告渠道（-18%）..."}

event: done
data: {"conversation_id":"0d6f...","request_id":"req_01J...","run_id":"5a2e...","latency_ms":1820,"status":"success"}
```

---

## 13. OpenAPI

- FastAPI 自动生成 `/docs`、`/openapi.json`。
- 所有请求/响应模型使用 Pydantic v2，禁止裸 `dict`。
- 错误响应统一由异常处理器转换。
- SSE 接口在 OpenAPI 中以 `text/event-stream` 标注，并附事件 schema 文档。
