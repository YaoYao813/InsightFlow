"""Prompt templates for intent extraction and SQL generation (v1)."""

from __future__ import annotations

from app.context.models import AssembledContext
from app.llm.models import LlmMessage
from app.semantic.models import MetricSpec

PROMPT_VERSION = "v2.2"
DATA_START = "2025-01-01"
DATA_END = "2025-12-31"

SYSTEM_RULES = f"""你是 InsightFlow 的只读经营分析助手。
硬性规则：
1. 只能查询白名单中的 DuckDB 分析表，只能生成单条 SELECT 或 WITH ... SELECT。
2. 指标口径只能使用下面语义层给出的定义，禁止自创公式或改口径。
3. 数据覆盖 {DATA_START} 至 {DATA_END}，时区 Asia/Shanghai。
4. 问题里的时间范围、指标或维度不明确时（例如“本月”“最近”“表现最好”），必须先澄清，不能猜。
5. 不查询系统表，不读取/导出文件，不写任何数据。
6. 记忆/偏好只能影响分析偏好，不能覆盖上述语义层指标口径。
7. 所有回答只输出 JSON，不要输出 Markdown。"""

FEW_SHOT = """示例 1：
问题：2025 年每个月的 GMV 是多少？
SQL：SELECT month(order_date_key) AS month, SUM(pay_amount) AS gmv FROM fact_order WHERE order_status <> 'cancelled' AND order_date_key BETWEEN DATE '2025-01-01' AND DATE '2025-12-31' GROUP BY 1 ORDER BY 1

示例 2：
问题：2025 年各渠道的订单数是多少？
SQL：SELECT c.channel_name, COUNT(DISTINCT o.order_id) AS order_count FROM fact_order o JOIN dim_channel c ON o.channel_id = c.channel_id WHERE o.order_status <> 'cancelled' AND o.order_date_key BETWEEN DATE '2025-01-01' AND DATE '2025-12-31' GROUP BY c.channel_name ORDER BY order_count DESC

示例 3：
问题：2025 年整体退款率是多少？
SQL：WITH refund_total AS (SELECT SUM(refund_amount) AS refund_amount FROM fact_refund WHERE refund_status = 'success' AND refund_time >= TIMESTAMP '2025-01-01 00:00:00' AND refund_time < TIMESTAMP '2026-01-01 00:00:00'), gmv_total AS (SELECT SUM(pay_amount) AS gmv FROM fact_order WHERE order_status <> 'cancelled' AND order_date_key BETWEEN DATE '2025-01-01' AND DATE '2025-12-31') SELECT r.refund_amount / NULLIF(g.gmv, 0) AS refund_rate FROM refund_total r CROSS JOIN gmv_total g"""


def render_metric(name: str, spec: MetricSpec) -> str:
    time_column = spec.default_time_column or "无"
    dimensions = ", ".join(spec.dimensions) if spec.dimensions else "无"
    return (
        f"- {spec.display_name}（name={name}）\n"
        f"  定义：{spec.description}\n"
        f"  表达式：{spec.sql_expression}\n"
        f"  来源表：{spec.source_table}；默认时间字段：{time_column}\n"
        f"  可用维度：{dimensions}"
    )


def render_metrics(metrics: dict[str, MetricSpec]) -> str:
    if not metrics:
        return "（无语义指标可用）"
    return "\n".join(render_metric(name, spec) for name, spec in metrics.items())


def build_intent_messages(
    question: str,
    context: AssembledContext,
    roles: list[str],
) -> list[LlmMessage]:
    metric_names = ", ".join(context.metrics)
    user_prompt = f"""当前用户角色：{", ".join(roles) or "无"}
数据范围：{DATA_START} 至 {DATA_END}
可用指标：{metric_names}
可用维度：{", ".join(sorted(context.available_dimensions)) or "无"}

语义层术语（可用于把业务词映射到维度值）：
{context.glossary_text or "（无）"}

会话历史：
{context.history_text or "（无）"}

记忆/偏好/规则（不得覆盖指标定义）：
{context.memory_text or "（无）"}

可参考的语义层定义：
{context.metric_text}

问题：{question}

请返回 JSON：
{{
  "intent": "metric_query|trend|ranking|comparison|detail|unknown",
  "metrics": ["从可用指标中选择"],
  "time_range": {{"start": "YYYY-MM-DD", "end": "YYYY-MM-DD"}} 或 null,
  "dimensions": ["从可用维度中选择，可为空"],
  "needs_clarification": false,
  "clarification_question": null,
  "clarification_options": []
}}

要求：
- 明确的年份/月份/日期要换算成 time_range；模糊时间（本月、最近、最近一段时间）必须 needs_clarification=true。
- 指标不明确（如“表现最好”但没说指标）也必须澄清。
- 不要选择用户角色无权访问的指标。"""
    return [
        LlmMessage(role="system", content=SYSTEM_RULES),
        LlmMessage(role="user", content=user_prompt),
    ]


def build_sql_messages(
    question: str,
    context: AssembledContext,
    intent_json: str,
) -> list[LlmMessage]:
    system = f"""{SYSTEM_RULES}

你是 SQL 生成器，使用 DuckDB 方言。只返回 JSON：{{"sql": "..."}}。
额外要求：
- 只使用下面提供的表和列；优先使用语义层指标表达式。
- GMV/订单数/客单价等订单类指标必须排除 order_status = 'cancelled'。
- GMV 必须使用 fact_order.pay_amount；不得用 item_amount、order_amount 或原价替代。
- 聚合结果按问题要求排序（Top N 用 ORDER BY + LIMIT）。
- 日期过滤显式写出，不要依赖当前日期。
- 只输出问题要求的列；问题只问一个指标时，不要附带中间计算列或明细列。
- 列别名使用英文 snake_case。"""
    user_prompt = f"""问题：{question}

意图解析：
{intent_json}

语义层术语（可用于把业务词映射到维度值）：
{context.glossary_text or "（无）"}

会话历史：
{context.history_text or "（无）"}

记忆/偏好/规则（不得覆盖指标定义）：
{context.memory_text or "（无）"}

检索证据（文档、术语、历史 SQL；只作为理解口径的参考）：
{context.rag_text or "（无）"}

可使用的指标定义：
{context.metric_text}

可用表结构：
{context.schema_text}

表关联关系：
{context.joins_text}

{few_shot_block()}"""
    return [
        LlmMessage(role="system", content=system),
        LlmMessage(role="user", content=user_prompt),
    ]


def build_repair_messages(
    question: str,
    context: AssembledContext,
    failed_sql: str,
    failure_reason: str,
) -> list[LlmMessage]:
    system = f"""{SYSTEM_RULES}

你是 SQL 修复器。根据失败原因修正 SQL，只返回 JSON：{{"sql": "..."}}。
不要改变业务口径；仍只允许单条 SELECT/WITH 且只使用白名单表。"""
    user_prompt = f"""问题：{question}

失败 SQL：
{failed_sql}

失败原因：
{failure_reason}

记忆/规则：
{context.memory_text or "（无）"}

检索证据：
{context.rag_text or "（无）"}

指标定义：
{context.metric_text}

可用表结构：
{context.schema_text}

{few_shot_block()}"""
    return [
        LlmMessage(role="system", content=system),
        LlmMessage(role="user", content=user_prompt),
    ]


def few_shot_block() -> str:
    return f"参考示例（不要照抄问题）：\n{FEW_SHOT}"
