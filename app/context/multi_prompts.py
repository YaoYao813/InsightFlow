"""Prompts for the minimal multi-agent business-analysis pipeline.

Planner decomposes a business question into self-contained read-only
sub-questions. Observer checks whether the collected evidence is sufficient.
Synthesis writes the final conclusion from executed evidence only.
"""

from __future__ import annotations

from app.context.prompts import DATA_END, DATA_START, PROMPT_VERSION
from app.llm.models import LlmMessage
from app.semantic.models import MetricSpec

MULTI_PROMPT_VERSION = f"{PROMPT_VERSION}+multi.9"

_PLANNER_SYSTEM = f"""你是 InsightFlow 的业务分析规划器。
平台只读，数据覆盖 {DATA_START} 至 {DATA_END}。
你的任务是把一个经营分析问题拆成 1-4 个可由只读取数助手独立回答的子问题。
硬性要求：
1. 只能使用语义层已有指标；不得发明指标或公式。
2. 每个子问题必须自带明确时间和范围，不能出现“最近”“本月”“它”等依赖上下文的指代。
3. 子问题要能单独生成一条只读 SQL；不要要求写操作。
4. 归因问题至少包含“对比/拆解”和“驱动或原因”两类证据。
5. 归因必须先查询整体指标在对比期的绝对值（如整体退款率），再拆渠道/原因；不能只查维度明细。
6. 权衡问题必须分别查询双方的核心指标绝对值，不能只查一方或只查原因明细。
7. GMV 与退款/退款率的权衡，必须包含净 GMV（GMV - 退款金额）作为比较基础之一。
8. 权衡问题只点名一个渠道/品类时，查询各渠道/各品类对比明细找到可比另一方，不要用全渠道合计替代。
9. 对比/环比/同比必须分别返回各期指标绝对值，再计算变化；不能只返回差值。
10. 增长/下降类对比除增长率/百分比外，必须同时返回变化额绝对值。
11. 问题提到季度、全年、月份时，子问题必须按该粒度返回汇总值，不能用更细的月度明细替代。
12. 归因时除变化额外，还要查询各期订单数、客单价、退款原因等驱动指标的绝对值。
13. 追问必须结合会话历史还原成完整问题。
14. 简单单指标查询、范围外问题或信息不足的问题返回 route=single，不要硬拆。
只返回 JSON，不要输出 Markdown。"""

_OBSERVER_SYSTEM = f"""你是 InsightFlow 的证据审查员。
平台只读，数据覆盖 {DATA_START} 至 {DATA_END}。
你只检查已执行证据是否足以回答原问题，不直接回答业务问题。
规则：
1. 只有缺失关键证据时才要求补充查询；不要重复已有查询。
2. 补充查询必须是自包含的只读业务问题，带明确时间范围。
3. 最多补充 2 个问题；无法补齐时标记 sufficient=false 并说明缺口。
4. 不得发明指标、口径或数据。
5. 对比类问题若证据只有差值、没有各期绝对值，必须补充查询。
6. 增长/下降问题若证据只有增长率、没有变化额绝对值，必须补充查询。
7. 问题要求季度/全年/月度汇总时，若证据只有更细的月度明细，必须补充对应粒度的汇总。
8. 归因问题若缺少整体指标绝对值，只有渠道/原因明细，必须补充整体查询。
9. 权衡问题若缺少任意一方的核心指标绝对值，必须补充该方查询。
10. GMV 与退款权衡若缺少净 GMV（GMV - 退款金额），必须补充查询或要求计算。
只返回 JSON，不要输出 Markdown。"""

_SYNTHESIS_SYSTEM = """你是 InsightFlow 的高级经营分析师。
你只能依据给定的查询证据回答，不能编造数字或指标口径。
写作要求：
1. 先给结论，再给证据；结论要直接回答用户问题。
2. 引用关键数字，并说明比较口径（同比/环比/整体 vs 渠道等）。
3. 归因问题要指出主要驱动，并使用“主要/原因/贡献/驱动”等因果表述。
4. 权衡问题要说明比较基础、净影响或优先级。
5. 明确说明假设、口径限制和不确定性，使用“口径/假设/可能/取决于”等表述。
6. 给出可执行的下一步，使用“建议/下一步/关注/优先”等表述。
7. 不要重复整张表；不要输出 JSON；不要声称执行了未给出的查询。
8. 如果证据不足，直接说明不足以及还需要什么证据。"""


def render_metric_catalog(metrics: dict[str, MetricSpec]) -> str:
    """Compact metric list for planning, without SQL expressions."""
    if not metrics:
        return "（无可用指标）"
    lines = []
    for name, spec in metrics.items():
        dimensions = ", ".join(spec.dimensions) if spec.dimensions else "无"
        lines.append(f"- {spec.display_name}（{name}）：{spec.description}；可用维度：{dimensions}")
    return "\n".join(lines)


def build_planner_messages(
    question: str,
    *,
    history_text: str,
    metric_catalog: str,
    dimensions: str,
    glossary_text: str,
) -> list[LlmMessage]:
    user_prompt = f"""原问题：{question}

会话历史：
{history_text or "（无）"}

可用指标：
{metric_catalog}

可用维度：{dimensions or "无"}

语义层术语（用于把业务词映射到维度值）：
{glossary_text or "（无）"}

请返回 JSON：
{{
  "route": "multi|single",
  "reasoning": "一句话说明为什么这样拆",
  "steps": [
    {{"question": "自包含的只读子问题", "purpose": "这个子问题提供什么证据"}}
  ]
}}

要求：
- multi 时 steps 为 1-4 个；single 时 steps 可为空。
- 归因：先查整体指标在对比期的绝对值，再定位渠道/原因变化，最后查驱动（订单数、客单价、退款原因）。
- 权衡：分别查询双方的核心指标绝对值，并说明比较基础；不能只查一方。
- GMV 与退款权衡：同时查询 GMV、退款金额，并计算净 GMV（GMV - 退款金额）。
- 只点名一个渠道/品类时：查询各渠道/各品类对比明细，找到业务上可比的另一方，不要用全渠道合计。
- 对比：每个子问题要返回各期绝对值；例如“11 月和 12 月分别的 GMV”，不要只问变化额。
- 粒度：季度问题查季度汇总（如 Q3、Q4），不要拆成 10/11/12 月。
- 追问：用历史补全指标、时间、维度，不要保留“那/它/呢”等指代。"""
    return [
        LlmMessage(role="system", content=_PLANNER_SYSTEM),
        LlmMessage(role="user", content=user_prompt),
    ]


def build_observer_messages(
    question: str,
    *,
    history_text: str,
    plan_text: str,
    evidence_text: str,
) -> list[LlmMessage]:
    user_prompt = f"""原问题：{question}

会话历史：
{history_text or "（无）"}

计划：
{plan_text}

已执行证据：
{evidence_text or "（无成功查询）"}

请返回 JSON：
{{
  "sufficient": true,
  "missing": ["还缺什么证据"],
  "followups": [
    {{"question": "自包含的补充只读子问题", "purpose": "补齐什么证据"}}
  ]
}}

要求：
- 已能回答原问题就 sufficient=true，followups 为空。
- 只补关键缺口；不要重复已执行查询；最多 2 个。"""
    return [
        LlmMessage(role="system", content=_OBSERVER_SYSTEM),
        LlmMessage(role="user", content=user_prompt),
    ]


def build_synthesis_messages(
    question: str,
    *,
    history_text: str,
    evidence_text: str,
) -> list[LlmMessage]:
    user_prompt = f"""原问题：{question}

会话历史：
{history_text or "（无）"}

查询证据：
{evidence_text or "（无成功查询）"}

请用中文给出最终分析。要求：
- 先结论，后证据；引用具体数字和比较口径。
- 归因说明主要驱动；权衡说明比较基础和优先级。
- 说明假设/口径限制，并给出下一步建议。
- 只使用上面的证据，不编造数字。"""
    return [
        LlmMessage(role="system", content=_SYNTHESIS_SYSTEM),
        LlmMessage(role="user", content=user_prompt),
    ]
