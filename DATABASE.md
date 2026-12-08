# InsightFlow 数据库设计

> 版本：v0.1（规划稿）  
> 关联文档：[ARCHITECTURE.md](ARCHITECTURE.md)、[API.md](API.md)

---

## 1. 存储总览

| 存储 | 用途 | 说明 |
|---|---|---|
| **PostgreSQL 16** | 元数据、会话、审计、评测、记忆、权限 | 主数据库，Alembic 管理迁移 |
| **DuckDB** | 本地分析数据（Parquet/CSV 快照） | MVP 默认 OLAP |
| **MySQL 只读副本** | 直接分析 FlashMall 数据 | 可选，只读账号 |
| **ClickHouse** | 大规模 OLAP | 可选，非 MVP |
| **Chroma / pgvector** | 语义检索向量 | MVP 默认 Chroma，可选 pgvector |
| **Milvus** | 大规模向量检索 | 可选 |
| **Redis 7** | 会话 checkpoint、查询缓存、限流 | 不存业务真相 |

**原则：PostgreSQL 存“元数据与运行记录”，OLAP 存“分析事实”，Redis 只存“可重建的缓存/会话”。**

---

## 2. PostgreSQL ER 图

```mermaid
erDiagram
    APP_USER ||--o{ USER_ROLE : has
    ROLE ||--o{ USER_ROLE : grants
    APP_USER ||--o{ CONVERSATION : owns
    CONVERSATION ||--o{ MESSAGE : contains
    CONVERSATION ||--o{ AGENT_RUN : runs
    AGENT_RUN ||--o{ TOOL_CALL : invokes
    AGENT_RUN ||--o{ QUERY_AUDIT : audits
    DATA_SOURCE ||--o{ TABLE_CATALOG : contains
    TABLE_CATALOG ||--o{ COLUMN_CATALOG : contains
    METRIC_DEFINITION ||--o{ METRIC_DIMENSION : has
    ROLE ||--o{ RLS_POLICY : applies
    ROLE ||--o{ COLUMN_MASK_POLICY : applies
    EVAL_SUITE ||--o{ EVAL_CASE : contains
    EVAL_SUITE ||--o{ EVAL_RUN : executes
    EVAL_RUN ||--o{ EVAL_RESULT : produces
    MESSAGE ||--o{ USER_FEEDBACK : receives
```

---

## 3. PostgreSQL 表结构

### 3.1 用户与权限

#### `app_user`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | UUID | PK, default gen_random_uuid() | 用户 ID |
| `username` | VARCHAR(64) | UNIQUE, NOT NULL | 登录名 |
| `email` | VARCHAR(255) | UNIQUE | 邮箱 |
| `password_hash` | VARCHAR(255) | | 本地登录用；SSO 可为空 |
| `display_name` | VARCHAR(128) | | 显示名 |
| `status` | VARCHAR(16) | NOT NULL, default 'active' | active/disabled |
| `created_at` | TIMESTAMPTZ | NOT NULL, default now() | |
| `updated_at` | TIMESTAMPTZ | NOT NULL, default now() | |

索引：`idx_app_user_status(status)`。

#### `role`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | UUID | PK | |
| `name` | VARCHAR(32) | UNIQUE, NOT NULL | admin/finance/operations/analyst/viewer |
| `description` | TEXT | | |
| `scopes` | JSONB | NOT NULL, default '[]' | 功能权限列表 |
| `enforce_rls` | BOOLEAN | NOT NULL, default false | true 时查询表必须有 RLS 策略 |
| `enforce_masking` | BOOLEAN | NOT NULL, default false | true 时 PII 列必须有脱敏策略 |
| `bypass_rls` | BOOLEAN | NOT NULL, default false | 显式绕过 RLS；enforce 优先 |
| `bypass_masking` | BOOLEAN | NOT NULL, default false | 显式绕过脱敏；enforce 优先 |
| `created_at` | TIMESTAMPTZ | NOT NULL, default now() | |

内置角色：

| 角色 | scopes | 说明 |
|---|---|---|
| `admin` | `*` | 全部权限，含审计/评测/记忆审批 |
| `finance` | `chat:ask, metric:read, schema:read, audit:read` | 财务指标 |
| `operations` | `chat:ask, metric:read, schema:read` | 运营指标 |
| `analyst` | `chat:ask, metric:read, schema:read, eval:run` | 分析师 |
| `viewer` | `metric:read` | 只读指标，不能问数 |

#### `user_role`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `user_id` | UUID | FK app_user(id), PK | |
| `role_id` | UUID | FK role(id), PK | |
| `created_at` | TIMESTAMPTZ | NOT NULL, default now() | |

#### `role_data_source`

显式授权角色可查询的数据源；没有记录即拒绝。

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `role_id` | UUID | FK role(id), PK | |
| `data_source_id` | UUID | FK data_source(id), PK | |
| `can_query` | BOOLEAN | NOT NULL, default true | |
| `created_at` | TIMESTAMPTZ | NOT NULL, default now() | |

#### `rls_policy`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | UUID | PK | |
| `role_id` | UUID | FK role(id) | 适用角色 |
| `data_source_id` | UUID | FK data_source(id) | 数据源 |
| `table_name` | VARCHAR(128) | NOT NULL | 逻辑表名 |
| `filter_expression` | TEXT | NOT NULL | SQL 过滤表达式，如 `channel_id IN (...)` |
| `description` | TEXT | | |
| `enabled` | BOOLEAN | NOT NULL, default true | |
| `created_at` | TIMESTAMPTZ | NOT NULL, default now() | |

#### `column_mask_policy`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | UUID | PK | |
| `role_id` | UUID | FK role(id) | |
| `column_id` | UUID | FK column_catalog(id) | |
| `mask_type` | VARCHAR(16) | NOT NULL | full/partial/hash |
| `config` | JSONB | | 如保留前 3 后 4 位 |
| `created_at` | TIMESTAMPTZ | NOT NULL, default now() | |

---

### 3.2 数据源与 Schema Catalog

#### `data_source`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | UUID | PK | |
| `name` | VARCHAR(64) | UNIQUE, NOT NULL | 如 `flashmall_ro`、`local_duckdb` |
| `type` | VARCHAR(16) | NOT NULL | duckdb/mysql/clickhouse |
| `dialect` | VARCHAR(16) | NOT NULL | duckdb/mysql/clickhouse |
| `connection_secret_ref` | VARCHAR(255) | NOT NULL | 密钥引用，不存明文 |
| `is_read_only` | BOOLEAN | NOT NULL, default true | 必须为 true |
| `status` | VARCHAR(16) | NOT NULL, default 'active' | active/disabled |
| `created_at` | TIMESTAMPTZ | NOT NULL, default now() | |

#### `table_catalog`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | UUID | PK | |
| `data_source_id` | UUID | FK data_source(id) | |
| `schema_name` | VARCHAR(64) | NOT NULL, default 'main' | |
| `table_name` | VARCHAR(128) | NOT NULL | |
| `description` | TEXT | | 业务描述 |
| `is_allowed` | BOOLEAN | NOT NULL, default true | 是否在白名单 |
| `row_count_estimate` | BIGINT | | 估算行数 |
| `created_at` | TIMESTAMPTZ | NOT NULL, default now() | |
| `updated_at` | TIMESTAMPTZ | NOT NULL, default now() | |

唯一约束：`uq_table_catalog(data_source_id, schema_name, table_name)`。

#### `column_catalog`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | UUID | PK | |
| `table_id` | UUID | FK table_catalog(id) | |
| `column_name` | VARCHAR(128) | NOT NULL | |
| `data_type` | VARCHAR(64) | NOT NULL | |
| `nullable` | BOOLEAN | NOT NULL, default true | |
| `is_pii` | BOOLEAN | NOT NULL, default false | 是否 PII |
| `description` | TEXT | | 业务含义 |
| `is_allowed` | BOOLEAN | NOT NULL, default true | 列白名单 |
| `created_at` | TIMESTAMPTZ | NOT NULL, default now() | |

唯一约束：`uq_column_catalog(table_id, column_name)`。

---

### 3.3 语义层

#### `metric_definition`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | UUID | PK | |
| `name` | VARCHAR(64) | UNIQUE, NOT NULL | 如 `gmv` |
| `display_name` | VARCHAR(128) | NOT NULL | 如 `GMV` |
| `description` | TEXT | NOT NULL | 业务定义/口径 |
| `sql_expression` | TEXT | NOT NULL | 聚合表达式，如 `SUM(pay_amount)` |
| `source_table` | VARCHAR(128) | NOT NULL | 如 `fact_order` |
| `default_time_column` | VARCHAR(64) | | 如 `order_date_key` |
| `owner` | VARCHAR(64) | | 指标负责人 |
| `access_roles` | JSONB | NOT NULL, default '[]' | 可访问角色 |
| `status` | VARCHAR(16) | NOT NULL, default 'draft' | draft/approved/deprecated |
| `version` | INTEGER | NOT NULL, default 1 | |
| `created_at` | TIMESTAMPTZ | NOT NULL, default now() | |
| `updated_at` | TIMESTAMPTZ | NOT NULL, default now() | |

#### `metric_dimension`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | UUID | PK | |
| `metric_id` | UUID | FK metric_definition(id) | |
| `dimension_name` | VARCHAR(64) | NOT NULL | 如 `channel` |
| `column_ref` | VARCHAR(128) | NOT NULL | 如 `dim_channel.channel_name` |
| `description` | TEXT | | |
| `created_at` | TIMESTAMPTZ | NOT NULL, default now() | |

唯一约束：`uq_metric_dimension(metric_id, dimension_name)`。

#### `glossary_term`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | UUID | PK | |
| `term` | VARCHAR(128) | UNIQUE, NOT NULL | 术语 |
| `synonyms` | JSONB | NOT NULL, default '[]' | 同义词 |
| `definition` | TEXT | NOT NULL | 定义 |
| `examples` | TEXT | | 示例 |
| `owner` | VARCHAR(64) | | |
| `status` | VARCHAR(16) | NOT NULL, default 'approved' | |
| `created_at` | TIMESTAMPTZ | NOT NULL, default now() | |

#### `join_relation`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | UUID | PK | |
| `left_table` | VARCHAR(128) | NOT NULL | |
| `right_table` | VARCHAR(128) | NOT NULL | |
| `join_type` | VARCHAR(16) | NOT NULL, default 'inner' | inner/left |
| `condition` | TEXT | NOT NULL | 如 `fact_order.user_id = dim_user.user_id` |
| `cardinality` | VARCHAR(16) | | 1:1/1:N/N:1 |
| `is_default` | BOOLEAN | NOT NULL, default false | |
| `description` | TEXT | | |
| `created_at` | TIMESTAMPTZ | NOT NULL, default now() | |

---

### 3.4 会话与运行轨迹

#### `conversation`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | UUID | PK | |
| `user_id` | UUID | FK app_user(id) | |
| `title` | VARCHAR(255) | | 首问摘要 |
| `data_source_id` | UUID | FK data_source(id) | |
| `status` | VARCHAR(16) | NOT NULL, default 'active' | active/archived |
| `created_at` | TIMESTAMPTZ | NOT NULL, default now() | |
| `updated_at` | TIMESTAMPTZ | NOT NULL, default now() | |
| `last_message_at` | TIMESTAMPTZ | | |

索引：`idx_conversation_user(user_id, last_message_at DESC)`。

#### `message`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | UUID | PK | |
| `conversation_id` | UUID | FK conversation(id) | |
| `role` | VARCHAR(16) | NOT NULL | user/assistant/tool/system |
| `content` | TEXT | NOT NULL | |
| `tool_calls` | JSONB | | |
| `tool_call_id` | VARCHAR(128) | | |
| `tokens` | INTEGER | | |
| `created_at` | TIMESTAMPTZ | NOT NULL, default now() | |

索引：`idx_message_conversation(conversation_id, created_at)`。

#### `agent_run`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | UUID | PK | |
| `conversation_id` | UUID | FK conversation(id) | |
| `request_id` | VARCHAR(64) | UNIQUE, NOT NULL | 请求追踪 |
| `user_id` | UUID | FK app_user(id) | |
| `question` | TEXT | NOT NULL | |
| `intent` | VARCHAR(32) | | |
| `status` | VARCHAR(16) | NOT NULL, default 'running' | running/success/failed/clarify |
| `model` | VARCHAR(64) | | |
| `prompt_tokens` | INTEGER | | |
| `completion_tokens` | INTEGER | | |
| `latency_ms` | INTEGER | | |
| `step_count` | INTEGER | default 0 | |
| `replan_count` | INTEGER | default 0 | |
| `answer` | TEXT | | |
| `error` | TEXT | | |
| `result_snapshot` | JSONB | | 有界结果快照，供确定性导出；最多 `QUERY_MAX_ROWS` 行 |
| `created_at` | TIMESTAMPTZ | NOT NULL, default now() | |

索引：`idx_agent_run_user(user_id, created_at DESC)`、`idx_agent_run_status(status)`。

`result_snapshot` 只保存已执行结果的列、行、答案、SQL、表名与引用，不保存 prompt、token 或额外 PII；导出接口不重跑 SQL。保留期与 `agent_run` 相同。

#### `tool_call`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | UUID | PK | |
| `agent_run_id` | UUID | FK agent_run(id) | |
| `tool_name` | VARCHAR(64) | NOT NULL | |
| `arguments` | JSONB | | 脱敏后 |
| `result_summary` | TEXT | | 摘要，不存大结果 |
| `success` | BOOLEAN | NOT NULL | |
| `error` | TEXT | | |
| `latency_ms` | INTEGER | | |
| `created_at` | TIMESTAMPTZ | NOT NULL, default now() | |

索引：`idx_tool_call_run(agent_run_id)`。

#### `query_audit`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | UUID | PK | |
| `agent_run_id` | UUID | FK agent_run(id) | |
| `user_id` | UUID | FK app_user(id) | |
| `data_source_id` | UUID | FK data_source(id) | |
| `question` | TEXT | | |
| `sql_text` | TEXT | NOT NULL | 实际执行/拦截的 SQL |
| `sql_hash` | VARCHAR(64) | NOT NULL | SHA-256 |
| `tables` | JSONB | | 涉及表 |
| `row_count` | INTEGER | | |
| `latency_ms` | INTEGER | | |
| `status` | VARCHAR(16) | NOT NULL | allowed/blocked/error/timeout |
| `block_reason` | TEXT | | |
| `result_preview` | TEXT | | 前 N 行/摘要，脱敏 |
| `created_at` | TIMESTAMPTZ | NOT NULL, default now() | |

索引：`idx_query_audit_user(user_id, created_at DESC)`、`idx_query_audit_status(status)`、`idx_query_audit_hash(sql_hash)`。

**审计表 append-only：应用层禁止 UPDATE/DELETE；保留策略由后台任务按时间归档。**

---

### 3.5 记忆

#### `memory_item`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | UUID | PK | |
| `scope` | VARCHAR(16) | NOT NULL | user/org/global |
| `owner_user_id` | UUID | FK app_user(id), nullable | user scope |
| `org_id` | VARCHAR(64) | nullable | org scope |
| `memory_type` | VARCHAR(32) | NOT NULL | preference/metric_rule/query_pattern/fact |
| `content` | TEXT | NOT NULL | |
| `embedding_ref` | VARCHAR(255) | | 向量 ID |
| `source` | VARCHAR(64) | | 来源 |
| `confidence` | NUMERIC(3,2) | default 1.00 | |
| `status` | VARCHAR(16) | NOT NULL, default 'active' | active/expired/revoked |
| `approved_by` | UUID | FK app_user(id) | |
| `approved_at` | TIMESTAMPTZ | | |
| `expires_at` | TIMESTAMPTZ | | |
| `created_at` | TIMESTAMPTZ | NOT NULL, default now() | |

索引：`idx_memory_scope(scope, owner_user_id, status)`。

#### `memory_candidate`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | UUID | PK | |
| `scope` | VARCHAR(16) | NOT NULL | |
| `owner_user_id` | UUID | FK app_user(id) | |
| `memory_type` | VARCHAR(32) | NOT NULL | |
| `content` | TEXT | NOT NULL | |
| `source_run_id` | UUID | FK agent_run(id) | |
| `reason` | TEXT | | 为什么建议记住 |
| `status` | VARCHAR(16) | NOT NULL, default 'pending' | pending/approved/rejected |
| `reviewed_by` | UUID | FK app_user(id) | |
| `reviewed_at` | TIMESTAMPTZ | | |
| `created_at` | TIMESTAMPTZ | NOT NULL, default now() | |

---

### 3.5.1 RAG 知识库

#### `rag_document`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | UUID | PK | |
| `source_type` | VARCHAR(32) | NOT NULL | metric/glossary/schema/doc/query_example |
| `source_id` | VARCHAR(128) | NOT NULL | 来源 ID |
| `title` | VARCHAR(255) | NOT NULL | 标题 |
| `data_source_id` | UUID | FK data_source(id) | 数据源隔离 |
| `access_roles` | JSONB | NOT NULL | 可见角色 |
| `version` | VARCHAR(16) | NOT NULL | 版本 |
| `content_hash` | VARCHAR(64) | NOT NULL | 增量去重 |
| `created_at/updated_at` | TIMESTAMPTZ | NOT NULL | |

唯一约束：`(source_type, source_id, version)`。

#### `rag_chunk`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | UUID | PK | |
| `document_id` | UUID | FK rag_document(id) | |
| `ordinal` | INTEGER | NOT NULL | 文档内顺序 |
| `text` | TEXT | NOT NULL | chunk 文本 |
| `token_count` | INTEGER | NOT NULL | 估算 token |
| `metadata` | JSONB | | section/breadcrumb 等 |
| `content_hash` | VARCHAR(64) | NOT NULL | |
| `created_at` | TIMESTAMPTZ | NOT NULL | |

唯一约束：`(document_id, ordinal)`。

### 3.6 评测

#### `eval_suite`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | UUID | PK | |
| `name` | VARCHAR(64) | UNIQUE, NOT NULL | |
| `description` | TEXT | | |
| `version` | VARCHAR(16) | NOT NULL | |
| `case_count` | INTEGER | NOT NULL, default 0 | |
| `created_at` | TIMESTAMPTZ | NOT NULL, default now() | |

#### `eval_case`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | UUID | PK | |
| `suite_id` | UUID | FK eval_suite(id) | |
| `case_key` | VARCHAR(64) | NOT NULL | 如 `agg-001` |
| `question` | TEXT | NOT NULL | |
| `expected_sql` | TEXT | | 金标准 SQL |
| `expected_result` | JSONB | | 金标准结果 |
| `category` | VARCHAR(32) | NOT NULL | aggregation/ranking/time_series/join/metric/ambiguity/security |
| `difficulty` | VARCHAR(16) | | easy/medium/hard |
| `required_role` | VARCHAR(32) | | |
| `tags` | JSONB | default '[]' | |
| `created_at` | TIMESTAMPTZ | NOT NULL, default now() | |

唯一约束：`uq_eval_case(suite_id, case_key)`。

#### `eval_run`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | UUID | PK | |
| `suite_id` | UUID | FK eval_suite(id) | |
| `model` | VARCHAR(64) | | |
| `prompt_version` | VARCHAR(32) | | |
| `status` | VARCHAR(16) | NOT NULL, default 'running' | running/passed/failed/error |
| `total_cases` | INTEGER | | |
| `passed_cases` | INTEGER | | |
| `metrics` | JSONB | | 准确率/拦截率/延迟等 |
| `started_at` | TIMESTAMPTZ | | |
| `finished_at` | TIMESTAMPTZ | | |
| `created_by` | UUID | FK app_user(id) | |

#### `eval_result`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | UUID | PK | |
| `eval_run_id` | UUID | FK eval_run(id) | |
| `case_id` | UUID | FK eval_case(id) | |
| `generated_sql` | TEXT | | |
| `execution_ok` | BOOLEAN | | |
| `result_match` | BOOLEAN | | |
| `score` | NUMERIC(5,2) | | |
| `failure_category` | VARCHAR(32) | | intent/metric/sql/permission/context/tool |
| `latency_ms` | INTEGER | | |
| `trace` | JSONB | | 工具轨迹/证据 |
| `created_at` | TIMESTAMPTZ | NOT NULL, default now() | |

索引：`idx_eval_result_run(eval_run_id)`。

---

### 3.7 反馈与缓存

#### `user_feedback`

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | UUID | PK | |
| `message_id` | UUID | FK message(id) | |
| `user_id` | UUID | FK app_user(id) | |
| `rating` | SMALLINT | | 1–5 |
| `comment` | TEXT | | |
| `created_at` | TIMESTAMPTZ | NOT NULL, default now() | |

#### `query_cache`（可选）

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `cache_key` | VARCHAR(128) | PK | `hash(datasource+role+sql+version)` |
| `sql_hash` | VARCHAR(64) | NOT NULL | |
| `result_json` | JSONB | NOT NULL | 结果（脱敏、限量） |
| `expires_at` | TIMESTAMPTZ | NOT NULL | |
| `created_at` | TIMESTAMPTZ | NOT NULL, default now() | |

---

## 4. OLAP 星型模型（DuckDB / MySQL 只读副本）

```mermaid
erDiagram
    DIM_DATE ||--o{ FACT_ORDER : date
    DIM_USER ||--o{ FACT_ORDER : user
    DIM_CHANNEL ||--o{ FACT_ORDER : channel
    FACT_ORDER ||--o{ FACT_ORDER_ITEM : contains
    DIM_PRODUCT ||--o{ FACT_ORDER_ITEM : product
    FACT_ORDER ||--o{ FACT_REFUND : refunds
    DIM_PRODUCT ||--o{ FACT_SECKILL_EVENT : seckill
    DIM_PRODUCT ||--o{ FACT_INVENTORY_SNAPSHOT : snapshot
```

### 4.1 维度表

#### `dim_date`

| 列 | 类型 | 说明 |
|---|---|---|
| `date_key` | DATE | PK |
| `year` | INTEGER | |
| `quarter` | INTEGER | |
| `month` | INTEGER | |
| `week` | INTEGER | ISO week |
| `day_of_week` | INTEGER | 1–7 |
| `is_weekend` | BOOLEAN | |
| `is_holiday` | BOOLEAN | |

#### `dim_user`

| 列 | 类型 | 说明 |
|---|---|---|
| `user_id` | BIGINT | PK |
| `username` | VARCHAR | |
| `email_masked` | VARCHAR | 脱敏 |
| `phone_masked` | VARCHAR | 脱敏 |
| `register_time` | TIMESTAMP | |
| `user_level` | VARCHAR | |
| `region` | VARCHAR | |
| `channel` | VARCHAR | 获客渠道 |

#### `dim_product`

| 列 | 类型 | 说明 |
|---|---|---|
| `product_id` | BIGINT | PK |
| `product_name` | VARCHAR | |
| `category_id` | BIGINT | |
| `category_name` | VARCHAR | |
| `brand` | VARCHAR | |
| `original_price` | DECIMAL(18,2) | |
| `status` | VARCHAR | |

#### `dim_channel`

| 列 | 类型 | 说明 |
|---|---|---|
| `channel_id` | BIGINT | PK |
| `channel_name` | VARCHAR | |
| `channel_type` | VARCHAR | 自然流量/广告/活动/私域 |

### 4.2 事实表

#### `fact_order`

| 列 | 类型 | 说明 |
|---|---|---|
| `order_id` | BIGINT | PK |
| `order_no` | VARCHAR | |
| `user_id` | BIGINT | FK dim_user |
| `channel_id` | BIGINT | FK dim_channel |
| `order_date_key` | DATE | FK dim_date |
| `order_time` | TIMESTAMP | |
| `order_status` | VARCHAR | paid/cancelled/refunded |
| `order_amount` | DECIMAL(18,2) | 原价金额 |
| `discount_amount` | DECIMAL(18,2) | |
| `pay_amount` | DECIMAL(18,2) | 实付 |
| `pay_time` | TIMESTAMP | |
| `cancel_time` | TIMESTAMP | |
| `is_new_user` | BOOLEAN | |
| `province` | VARCHAR | |
| `city` | VARCHAR | |

索引：`(order_date_key, channel_id)`、`(user_id)`。

#### `fact_order_item`

| 列 | 类型 | 说明 |
|---|---|---|
| `order_item_id` | BIGINT | PK |
| `order_id` | BIGINT | FK fact_order |
| `product_id` | BIGINT | FK dim_product |
| `quantity` | INTEGER | |
| `unit_price` | DECIMAL(18,2) | |
| `item_amount` | DECIMAL(18,2) | |
| `discount_amount` | DECIMAL(18,2) | |

#### `fact_refund`

| 列 | 类型 | 说明 |
|---|---|---|
| `refund_id` | BIGINT | PK |
| `order_id` | BIGINT | FK fact_order |
| `order_item_id` | BIGINT | FK fact_order_item |
| `refund_time` | TIMESTAMP | |
| `refund_amount` | DECIMAL(18,2) | |
| `refund_reason` | VARCHAR | |
| `refund_status` | VARCHAR | |

#### `fact_seckill_event`

| 列 | 类型 | 说明 |
|---|---|---|
| `event_id` | BIGINT | PK |
| `product_id` | BIGINT | FK dim_product |
| `seckill_price` | DECIMAL(18,2) | |
| `stock` | INTEGER | |
| `start_time` | TIMESTAMP | |
| `end_time` | TIMESTAMP | |
| `status` | VARCHAR | pending/running/ended |
| `sold_count` | INTEGER | |
| `gmv` | DECIMAL(18,2) | |

#### `fact_inventory_snapshot`

| 列 | 类型 | 说明 |
|---|---|---|
| `snapshot_id` | BIGINT | PK |
| `product_id` | BIGINT | FK dim_product |
| `snapshot_time` | TIMESTAMP | |
| `stock` | INTEGER | |
| `locked_stock` | INTEGER | |
| `available_stock` | INTEGER | |

---

## 5. 核心指标定义（示例）

| 指标 | 表达式 | 来源 | 说明 |
|---|---|---|---|
| `gmv` | `SUM(fact_order.pay_amount)` | fact_order | 成交总额，按下单时间，排除取消 |
| `aov` | `gmv / COUNT(DISTINCT order_id)` | fact_order | 客单价 |
| `conversion_rate` | `paid_orders / visits` | fact_order + 埋点 | 需另接流量表 |
| `repurchase_rate` | `复购用户 / 购买用户` | fact_order | 窗口内 ≥2 单 |
| `refund_rate` | `SUM(refund_amount) / gmv` | fact_refund | |
| `sku_sell_through` | `sold_qty / stock` | fact_order_item + inventory | |
| `channel_roi` | `gmv / channel_cost` | 广告表 + fact_order | 需广告成本表 |

> 指标必须写入 `semantic/metrics/*.yaml` 并同步到 `metric_definition`；两者由 loader 校验一致性。

---

## 6. 向量集合

### `semantic_docs`

| 字段 | 说明 |
|---|---|
| `id` | 文档块 ID |
| `text` | 文本 |
| `metadata.source_type` | metric/glossary/schema/doc/query_example |
| `metadata.source_id` | 来源 ID |
| `metadata.title` | 标题 |
| `metadata.data_source_id` | 数据源隔离 |
| `metadata.access_roles` | 可访问角色 |
| `metadata.version` | 版本 |
| `metadata.url` | 可选链接 |

### `query_examples`

| 字段 | 说明 |
|---|---|
| `id` | 示例 ID |
| `text` | question |
| `metadata.sql` | 对应的 SQL |
| `metadata.metrics` | 涉及指标 |
| `metadata.tables` | 涉及表 |
| `metadata.approved` | 是否已批准 |
| `metadata.data_source_id` | 数据源 |

---

## 7. Redis Key 设计

| Key | 类型 | TTL | 用途 |
|---|---|---|---|
| `if:session:{conversation_id}` | String/JSON | 7d | LangGraph checkpoint |
| `if:cache:query:{cache_key}` | String/JSON | 5m | 查询结果缓存 |
| `if:rate:{user_id}:{minute}` | Counter | 60s | 限流 |
| `if:lock:eval:{run_id}` | String | 1h | 评测任务锁 |
| `if:lock:ingest:{source_id}` | String | 1h | 数据导入锁 |

禁止在 Redis 存业务真相/PII 明文。

---

## 8. 索引与保留策略

| 表 | 索引 | 保留 |
|---|---|---|
| `query_audit` | `(user_id, created_at)`, `(status)`, `(sql_hash)` | 180 天（可配置） |
| `agent_run` | `(user_id, created_at)`, `(status)` | 90 天 |
| `message` | `(conversation_id, created_at)` | 180 天 |
| `tool_call` | `(agent_run_id)` | 90 天 |
| `eval_result` | `(eval_run_id)` | 1 年 |
| `memory_item` | `(scope, owner_user_id, status)` | 直至撤销/过期 |
| `query_cache` | `(expires_at)` | 按 TTL 清理 |

---

## 9. 数据治理

1. **PII**：`column_catalog.is_pii` 标记；查询结果按 `column_mask_policy` 脱敏；日志不记录明文。
2. **RLS**：`rls_policy.filter_expression` 在 SQL 治理阶段强制注入；不依赖应用层过滤。
3. **审计**：`query_audit` append-only；拦截也记录；审计保留期满足合规。
4. **密钥**：`data_source.connection_secret_ref` 只存引用；真实密钥放环境变量/密钥管理。
5. **只读**：`data_source.is_read_only` 必须为 true；执行器连接设置 read-only。
6. **租户隔离**：所有记忆/评测/会话按 `user_id`/`org_id` 隔离；向量检索带 `data_source_id`/角色过滤。
7. **数据质量**：OLAP 同步后跑行数/空值/主键唯一性检查；异常阻断评测基线更新。

---

## 10. 迁移与初始化

- PostgreSQL：Alembic 迁移；`alembic upgrade head`。
- 初始化脚本：`python -m app.db.init`（内置角色、管理员、示例数据源）。
- DuckDB：`python -m app.data.build_warehouse` 生成固定随机种子的本地分析快照（Phase 1）；后续可从 `data/raw/*.parquet|csv` 导入。
- 语义层：`python -m app.semantic.loader --validate` 校验 YAML；加 `--sync` 同步到 PostgreSQL。
- 评测集：`python -m app.evals.load --suite smoke --sync` 导入 JSON；不加 `--sync` 仅校验。
- 本地种子：由 `python -m app.data.build_warehouse --seed 42 --orders 1800` 生成，便于无 FlashMall 环境开发。

---

## 11. 与 FlashMall 表的映射建议

| FlashMall 表 | InsightFlow OLAP | 说明 |
|---|---|---|
| `orders` | `fact_order` | 订单主表 |
| `order_items` | `fact_order_item` | 订单明细 |
| `product` | `dim_product` | 商品 |
| `product_stock` | `fact_inventory_snapshot` | 库存快照 |
| `user` | `dim_user` | 用户（脱敏） |
| `seckill_event` | `fact_seckill_event` | 秒杀活动 |
| 退款表 | `fact_refund` | 退款 |
| 渠道/广告表 | `dim_channel` / 成本表 | 如无则用活动/来源字段推导 |

> 映射由 `app/data/sync_flashmall.py` 完成；只读同步，不反向写入。
