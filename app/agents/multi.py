"""Minimal multi-agent pipeline for business analysis.

Planner decomposes a question into self-contained read-only sub-questions.
Each sub-question is executed by the existing single agent, so every SQL still
goes through the same intent, guard, execution and audit path. Observer checks
evidence completeness and may add at most a few follow-ups. Synthesis writes a
conclusion grounded in the executed evidence only.

AGENT_MODE=auto routes analysis questions here and lookups to the single
agent; AGENT_MODE=multi forces this runner's own routing gate.
"""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from decimal import Decimal
from typing import Any, Literal

from pydantic import ConfigDict, Field, ValidationError

from app.agents.base import EventEmitter
from app.agents.models import AgentErrorInfo, AgentEvent, AgentOutcome, IntentResult, TimeRange
from app.agents.plan_templates import TemplatePlan, build_template_plan, latest_history_period
from app.agents.single import (
    SingleAgentRunner,
    _format_cell,
    _is_business_question,
    _is_write_request,
)
from app.context.multi_prompts import (
    MULTI_PROMPT_VERSION,
    build_planner_messages,
    build_synthesis_messages,
    render_metric_catalog,
)
from app.core.auth import UserContext
from app.core.errors import AppError
from app.core.logging import get_logger
from app.core.metrics import record_subqueries
from app.core.schemas import BaseSchema
from app.llm.models import LlmClient, LlmResponse, parse_json_object
from app.memory.models import MemorySnippet
from app.rag.retrieval import RagRetriever
from app.semantic.catalog import SemanticCatalog
from app.sql.executor import ReadOnlyExecutor

logger = get_logger(__name__)

_PLANNER_MAX_TOKENS = 1000
_SYNTHESIS_MAX_TOKENS = 500

_MULTI_TOKENS = (
    "为什么",
    "原因",
    "主要",
    "驱动",
    "贡献",
    "拆",
    "对比",
    "相比",
    "增长",
    "下降",
    "影响",
    "值得",
    "质量",
    "应该",
    "优先",
    "处理",
    "更好",
    "哪个",
    "最多",
    "权衡",
)
_FOLLOWUP_TOKENS = ("那", "呢", "按", "拆", "只看", "也", "一起", "它", "继续")
# A question needs an analysis intent, not just a comparison or follow-up word,
# before the planner is worth its extra calls. Pure lookups, comparisons and
# metric-only follow-ups stay on the single agent, which already handles them.
_ANALYSIS_GATE_TOKENS = (
    "为什么",
    "原因",
    "主要",
    "值得",
    "质量",
    "影响",
    "应该",
    "优先",
    "拆",
    "权衡",
    "最多",
    "更好",
)
_AMBIGUOUS_TOKENS = (
    "最近",
    "本月",
    "上月",
    "上周",
    "本周",
    "今年",
    "去年",
    "昨天",
    "今天",
    "这个",
    "那个",
)
_ATTRIBUTION_TOKENS = (
    "为什么",
    "原因",
    "驱动",
    "贡献",
    "下降",
    "增长",
    "主要",
    "拆",
    "对比",
    "相比",
)
_TRADEOFF_TOKENS = ("影响更大", "值得", "质量", "权衡", "应该", "优先", "更好", "哪个影响")
_KIND_ATTR = "attribution"
_KIND_TRADEOFF = "tradeoff"
_KIND_FOLLOWUP = "followup"
_KIND_GENERAL = "general"

QuestionKind = Literal["attribution", "tradeoff", "followup", "general"]


class PlanStep(BaseSchema):
    question: str = Field(min_length=1, max_length=400)
    purpose: str = ""
    # Optional structured intent. When present and valid, the sub-question can
    # skip the intent LLM and go straight to SQL generation.
    intent: str = ""
    metrics: list[str] = Field(default_factory=list)
    time_range: dict[str, str] | None = None
    dimensions: list[str] = Field(default_factory=list)


class PlanResult(BaseSchema):
    model_config = ConfigDict(extra="ignore")

    route: Literal["single", "multi"] = "multi"
    reasoning: str = ""
    steps: list[PlanStep] = Field(default_factory=list)


class ObserverResult(BaseSchema):
    model_config = ConfigDict(extra="ignore")

    sufficient: bool = True
    missing: list[str] = Field(default_factory=list)
    followups: list[PlanStep] = Field(default_factory=list)


async def _noop_emit(event: AgentEvent) -> None:
    return None


def _history_text(history: list[dict[str, Any]] | None) -> str:
    if not history:
        return ""
    lines = []
    for message in history[-6:]:
        content = str(message.get("content", "")).replace("\n", " ")[:260]
        lines.append(f"- {message.get('role', 'user')}: {content}")
    return "\n".join(lines)


def _kind(question: str, history: list[dict[str, Any]] | None) -> QuestionKind:
    if any(token in question for token in _TRADEOFF_TOKENS):
        return _KIND_TRADEOFF
    if any(token in question for token in _ATTRIBUTION_TOKENS):
        return _KIND_ATTR
    if history and any(token in question for token in _FOLLOWUP_TOKENS):
        return _KIND_FOLLOWUP
    return _KIND_GENERAL


def should_use_multi(
    question: str,
    history: list[dict[str, Any]] | None,
    metric_labels: dict[str, str],
) -> bool:
    """Cheap deterministic gate; the planner still sees the question."""
    if _is_write_request(question):
        return False
    if _history_reason_followup(question, history or []) is not None:
        return True
    causal = any(
        token in question
        for token in (
            "为什么",
            "主要",
            "值得",
            "影响",
            "质量",
            "应该",
            "优先",
            "拆",
            "权衡",
            "增长",
            "下降",
        )
    )
    if (
        any(
            token in question
            for token in (
                "前3",
                "前 3",
                "前3名",
                "最高",
                "最低",
                "超过",
                "大于",
                "小于",
                "至少",
                "以上",
            )
        )
        and not causal
    ):
        # Pure ranking/filter aggregation should stay on the single agent.
        # "退款原因" here is a dimension, not a request for causal analysis.
        return False
    if "最多" in question and not causal:
        return False
    if not _is_business_question(question) and not history:
        return False
    if not re.search(r"20\d{2}", question) and not history:
        if any(token in question for token in _AMBIGUOUS_TOKENS):
            return False
    if not history and not any(token in question for token in _ANALYSIS_GATE_TOKENS):
        return False
    matched = {
        name
        for name, label in metric_labels.items()
        if name.lower() in question.lower() or (label and label in question)
    }
    if len(matched) >= 2:
        return True
    return any(token in question for token in _MULTI_TOKENS)


def _sanitize_steps(steps: list[PlanStep], *, limit: int) -> list[PlanStep]:
    result: list[PlanStep] = []
    seen: set[str] = set()
    for step in steps:
        question = " ".join(step.question.split())
        if not question or _is_write_request(question):
            continue
        key = question.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(
            PlanStep(
                question=question,
                purpose=step.purpose.strip()[:300],
                intent=step.intent,
                metrics=list(step.metrics),
                time_range=step.time_range,
                dimensions=list(step.dimensions),
            )
        )
        if len(result) >= limit:
            break
    return result


def _plan_from_template(template: TemplatePlan) -> PlanResult:
    return PlanResult(
        route="multi",
        reasoning=template.reason,
        steps=[
            PlanStep(
                question=step.question,
                purpose="模板计划",
                intent=step.intent,
                metrics=list(step.metrics),
                time_range=step.period.as_range(),
                dimensions=list(step.dimensions),
            )
            for step in template.steps
        ],
    )


def _precomputed_intent(step: PlanStep) -> IntentResult | None:
    """Build a typed intent from the planner step, if it is complete enough."""
    if not step.metrics:
        return None
    time_range = None
    if step.time_range is not None:
        try:
            time_range = TimeRange.model_validate(step.time_range)
        except ValidationError:
            return None
    intent_name = (
        step.intent
        if step.intent
        in {
            "metric_query",
            "trend",
            "ranking",
            "comparison",
            "detail",
        }
        else "metric_query"
    )
    return IntentResult(
        intent=intent_name,
        metrics=step.metrics[:6],
        time_range=time_range,
        dimensions=step.dimensions[:8],
    )


def _glossary_text(catalog: SemanticCatalog, text: str, roles: list[str]) -> str:
    lowered = text.lower()
    lines = []
    for term in catalog.search_glossary(text, top_k=8, roles=roles):
        if term.term.lower() in lowered or any(
            synonym and synonym.lower() in lowered for synonym in term.synonyms
        ):
            lines.append(f"- {term.term}：{term.definition}")
    return "\n".join(lines[:8])


def _select_rows(
    rows: list[list[Any]],
    columns: list[str],
    max_rows: int,
) -> list[list[Any]]:
    """Keep dimension rows that matter, not just the first N.

    A channel result with six rows previously lost its largest row because the
    synthesis prompt kept only the first five. Preserve small results entirely
    and, for larger ones, include first/last rows plus numeric extremes and the
    largest absolute change.
    """
    if len(rows) <= max_rows:
        return rows
    numeric: list[tuple[int, list[tuple[float, int]]]] = []
    for index, _name in enumerate(columns):
        values = [
            (float(row[index]), row_index)
            for row_index, row in enumerate(rows)
            if index < len(row)
            and isinstance(row[index], (Decimal, int, float))
            and not isinstance(row[index], bool)
        ]
        if values:
            numeric.append((index, values))
    prioritized: list[int] = []
    for index in list(range(min(2, len(rows)))) + list(range(max(0, len(rows) - 2), len(rows))):
        if index not in prioritized:
            prioritized.append(index)
    for index, name in enumerate(columns):
        values = next((items for col, items in numeric if col == index), None)
        if not values:
            continue
        if any(token in name.lower() for token in ("change", "delta", "diff", "变化")):
            ranked = sorted(values, key=lambda item: abs(item[0]), reverse=True)
        else:
            ranked = sorted(values, key=lambda item: item[0], reverse=True)
        for _value, row_index in ranked[:2] + sorted(values)[:1]:
            if row_index not in prioritized:
                prioritized.append(row_index)
    if len(prioritized) < max_rows:
        step = max(1, len(rows) // max_rows)
        for index in range(0, len(rows), step):
            if index not in prioritized:
                prioritized.append(index)
            if len(prioritized) >= max_rows:
                break
    selected = sorted(prioritized[:max_rows])
    return [rows[index] for index in selected]


def _evidence_text(
    results: list[tuple[PlanStep, AgentOutcome]],
    *,
    max_rows: int = 8,
) -> str:
    """Compact evidence for synthesis: columns and numbers, no SQL/answers."""
    lines: list[str] = []
    for index, (step, outcome) in enumerate(results, start=1):
        if outcome.status != "success":
            lines.append(f"{index}. {step.question}（状态：{outcome.status}）")
            continue
        lines.append(f"{index}. {step.question}")
        if outcome.columns:
            columns = [column.name for column in outcome.columns]
            lines.append(f"   列：{', '.join(columns)}")
            selected = _select_rows(outcome.rows, columns, max_rows)
            for row in selected:
                pairs = [
                    f"{columns[i]}={_format_cell(value, columns[i])}"
                    for i, value in enumerate(row)
                    if i < len(columns)
                ]
                lines.append("   - " + "；".join(pairs))
            if outcome.row_count > max_rows:
                lines.append(f"   （共 {outcome.row_count} 行，列出关键 {len(selected)} 行）")
    return "\n".join(lines)


def _needs_amount_delta(
    question: str,
    history: list[dict[str, Any]],
    results: list[tuple[PlanStep, AgentOutcome]],
) -> bool:
    """Detect an explicit growth/decline question without an absolute delta.

    "Grew 117%" is not enough when the answer needs the amount of change; the
    deterministic follow-up makes the evidence requirement reliable across
    model runs.
    """
    history_text = " ".join(str(message.get("content", "")) for message in history[-6:])
    text = f"{question} {history_text}"
    if not any(token in text for token in ("增长", "下降")):
        return False
    if not any(token in text for token in ("对比", "相比", "环比", "同比", "比 ")):
        return False
    # Only add a separate delta query when the question explicitly asks for a
    # growth/decline magnitude. "Which channel fell most?" is ranking, not a
    # request for a delta value.
    if not re.search(
        r"(增长|下降).{0,6}(多少|百分比|率|额|幅)|降幅|变化多少",
        text,
    ):
        return False
    amount_markers = ("change", "delta", "diff", "增长额", "变化额", "差值")
    percentage_markers = ("pct", "rate", "percent", "率", "占比")
    for _step, outcome in results:
        if outcome.status != "success":
            continue
        for column in outcome.columns:
            name = column.name.lower()
            if any(marker in name for marker in amount_markers) and not any(
                marker in name for marker in percentage_markers
            ):
                return False
    return True


def _needs_scale_baseline(
    question: str,
    history: list[dict[str, Any]],
    results: list[tuple[PlanStep, AgentOutcome]],
) -> bool:
    """Refund-rate investment trade-offs need GMV/order scale, not rate alone."""
    text = f"{question} {' '.join(str(m.get('content', '')) for m in history[-6:])}"
    if "退款" not in text:
        return False
    if not any(
        token in question for token in ("值得", "继续投", "影响更大", "优先", "应该", "投入")
    ):
        return False
    for _step, outcome in results:
        if outcome.status != "success":
            continue
        for column in outcome.columns:
            name = column.name.lower()
            if "gmv" in name or "pay_amount" in name or "sales" in name:
                return False
    return True


_REASON_DIMENSIONS = {
    "品牌": "brand",
    "品类": "category",
    "用户等级": "user_level",
    "省份": "province",
    "区域": "region",
}
_MEASURE_PREFERENCE = ("amount", "gmv", "count", "rate")


def _needs_reason_cross(
    question: str,
    results: list[tuple[PlanStep, AgentOutcome]],
    history: list[dict[str, Any]] | None = None,
) -> tuple[str, str, PlanStep] | None:
    """Top brand/category/level/province/region in a refund question needs a reason split."""
    text = question
    if history:
        text = f"{question} {' '.join(str(m.get('content', '')) for m in history[-6:])}"
    if "原因" not in text or "退款" not in text:
        return None
    for label, dimension in _REASON_DIMENSIONS.items():
        if label not in text:
            continue
        for step, outcome in results:
            if outcome.status != "success" or not outcome.columns:
                continue
            columns = [column.name.lower() for column in outcome.columns]
            if dimension not in columns:
                continue
            if "refund_reason" in columns:
                # The result already carries the reason split; no follow-up.
                continue
            dimension_index = columns.index(dimension)
            measure_candidates = [
                index
                for index in range(len(columns))
                if index != dimension_index
                and any(
                    index < len(row)
                    and isinstance(row[index], (Decimal, int, float))
                    and not isinstance(row[index], bool)
                    for row in outcome.rows
                )
            ]
            if not measure_candidates:
                continue
            measure_index = min(
                measure_candidates,
                key=lambda index: next(
                    (
                        order
                        for order, token in enumerate(_MEASURE_PREFERENCE)
                        if token in columns[index]
                    ),
                    len(_MEASURE_PREFERENCE),
                ),
            )
            numeric = [
                (float(row[measure_index]), row)
                for row in outcome.rows
                if measure_index < len(row)
                and isinstance(row[measure_index], (Decimal, int, float))
                and not isinstance(row[measure_index], bool)
            ]
            if not numeric:
                continue
            _value, top_row = max(numeric, key=lambda item: item[0])
            if dimension_index >= len(top_row):
                continue
            top = str(top_row[dimension_index])
            if top:
                return dimension, top, step
    return None


def _period_label(time_range: dict[str, str] | None) -> str:
    if not time_range or not time_range.get("start"):
        return "2025年"
    start = time_range["start"]
    end = time_range.get("end") or start
    year, month = start[:4], int(start[5:7])
    if month == 1 and end[5:7] == "12":
        return f"{year}年"
    if start[:7] == end[:7]:
        return f"{year}年{month}月"
    return f"{year}年"


def _reason_cross_followup(dimension: str, top: str, step: PlanStep) -> PlanStep:
    suffix = {
        "brand": "品牌",
        "category": "品类",
        "user_level": "用户",
        "region": "区域",
    }.get(dimension, "")
    if dimension == "user_level" and top.endswith("用户"):
        suffix = ""
    period = _period_label(step.time_range)
    return PlanStep(
        question=f"{period}{top}{suffix}各退款原因的退款金额分别是多少？",
        purpose="补齐目标维度内的退款原因",
        intent="comparison",
        metrics=["refund_amount"],
        time_range=step.time_range,
        dimensions=["refund_reason"],
    )


_HISTORY_DIMENSION_KEYS = {
    "region": "region",
    "province": "province",
    "brand": "brand",
    "brand_name": "brand",
    "category": "category",
    "category_name": "category",
    "channel": "channel",
    "channel_name": "channel",
    "user_level": "user_level",
}
_HISTORY_KV = re.compile(
    r"\b(region|province|brand|brand_name|category|category_name|channel|channel_name|user_level)"
    r"\s*[=:：]\s*([^\s；;，,\n]+)"
)


def _history_reason_followup(
    question: str,
    history: list[dict[str, Any]],
) -> PlanStep | None:
    """Carry a resolved dimension value into a follow-up reason query.

    A single-agent ranking answer is rendered as ``region=华中；
    refund_amount=...``. When the next turn asks for the reason, re-query the
    reason breakdown for that value instead of losing the dimension.
    """
    if "原因" not in question or "退款原因" in question:
        return None
    context = " ".join(str(message.get("content", "")) for message in history[-4:])
    if "退款" not in context and "refund" not in context.lower():
        return None
    prior_user = next(
        (message for message in reversed(history) if message.get("role") == "user"),
        None,
    )
    prior_text = str(prior_user.get("content", "")) if prior_user else ""
    if not any(
        token in prior_text for token in ("最高", "最低", "排名", "第一", "top", "最多", "最少")
    ):
        return None
    for message in reversed(history):
        if message.get("role") != "assistant":
            continue
        match = _HISTORY_KV.search(str(message.get("content", "")))
        if not match:
            return None
        dimension = _HISTORY_DIMENSION_KEYS[match.group(1)]
        value = match.group(2).strip().strip("'\"")
        if not value or len(value) > 40:
            continue
        period = latest_history_period(history)
        suffix = {
            "brand": "品牌",
            "category": "品类",
            "user_level": "用户",
            "region": "区域",
            "channel": "渠道",
        }.get(dimension, "")
        if dimension == "user_level" and value.endswith("用户"):
            suffix = ""
        label = period.label if period else ""
        return PlanStep(
            question=f"{label}{value}{suffix}各退款原因的退款金额分别是多少？",
            purpose="跨轮补齐上一轮目标维度内的退款原因",
            intent="comparison",
            metrics=["refund_amount"],
            time_range=period.as_range() if period else None,
            dimensions=["refund_reason"],
        )
    return None


def _scale_followup(steps: list[PlanStep]) -> PlanStep:
    base = steps[0].question.rstrip("。？? ")[:300]
    return PlanStep(
        question=f"{base}；同时返回 GMV 和订单数作为规模基线。",
        purpose="补齐规模基线",
    )


def _needs_net_gmv(
    question: str,
    history: list[dict[str, Any]],
    results: list[tuple[PlanStep, AgentOutcome]],
) -> bool:
    """GMV-vs-refund trade-offs need the net GMV comparison basis."""
    text = f"{question} {' '.join(str(m.get('content', '')) for m in history[-6:])}"
    if "GMV" not in text.upper() or "退款" not in text:
        return False
    if not any(token in question for token in ("影响更大", "净 GMV", "净GMV")):
        return False
    for _step, outcome in results:
        if outcome.status != "success":
            continue
        if any("net" in column.name.lower() or "净" in column.name for column in outcome.columns):
            return False
    return True


def _needs_period_split(step: PlanStep, outcome: AgentOutcome) -> bool:
    """Driver queries must keep the comparison periods, not collapse to one row."""
    question = step.question
    has_two_months = len(re.findall(r"(?:20\d{2}\s*年\s*)?\d{1,2}\s*月", question)) >= 2
    has_two_quarters = len(re.findall(r"Q[1-4]", question, flags=re.IGNORECASE)) >= 2
    if not (has_two_months or has_two_quarters):
        return False
    if not any(token in question.lower() for token in ("订单数", "客单价", "order_count", "aov")):
        return False
    columns = [column.name.lower() for column in outcome.columns]
    if any(
        marker in name
        for name in columns
        for marker in ("month", "date", "period", "quarter", "季度")
    ):
        return False
    if any(marker in name for name in columns for marker in ("change", "delta", "diff", "变化")):
        return False
    return outcome.row_count > 0


_PRIOR_QUARTER = {
    "第四季度": ("第三季度", "2025-07-01 至 2025-09-30"),
    "Q4": ("第三季度", "2025-07-01 至 2025-09-30"),
    "第三季度": ("第二季度", "2025-04-01 至 2025-06-30"),
    "Q3": ("第二季度", "2025-04-01 至 2025-06-30"),
    "第二季度": ("第一季度", "2025-01-01 至 2025-03-31"),
    "Q2": ("第一季度", "2025-01-01 至 2025-03-31"),
}


def _needs_prior_quarter(
    question: str,
    history: list[dict[str, Any]],
    results: list[tuple[PlanStep, AgentOutcome]],
) -> str | None:
    """A quarter-over-quarter claim needs the prior quarter's baseline."""
    text = f"{question} {' '.join(str(m.get('content', '')) for m in history[-6:])}"
    if not any(token in question for token in ("增长", "下降", "质量")):
        return None
    for current, (prior, dates) in _PRIOR_QUARTER.items():
        if current not in text:
            continue
        if any(prior in step.question for step, _o in results):
            return None
        return f"{prior}（{dates}）"
    return None


def _prior_quarter_followup(steps: list[PlanStep], prior: str) -> PlanStep:
    base = steps[0].question.rstrip("。？? ")[:280]
    return PlanStep(
        question=f"{base}；同时返回 2025 年{prior}的对应指标作为对比基准。",
        purpose="补齐上一季度对比基准",
    )


def _period_split_followup(step: PlanStep) -> PlanStep:
    base = step.question.rstrip("。？? ")[:300]
    return PlanStep(
        question=f"{base}；请按对比期分别返回每期的绝对值，不要只返回单行汇总。",
        purpose="补齐分期驱动证据",
    )


def _delta_followup(steps: list[PlanStep]) -> PlanStep:
    base = steps[0].question.rstrip("。？? ")[:340]
    labels: list[str] = []
    for step in steps:
        if step.time_range and step.time_range.get("start"):
            year, month = step.time_range["start"][:7].split("-")
            labels.append(f"{year}年{int(month)}月")
    unique = sorted(set(labels))
    if len(unique) >= 2:
        # The template plan splits periods into separate steps; ask for the
        # delta over the full span instead of basing it on only the first step.
        for label in unique:
            if label in base:
                base = base.replace(label, "和".join(unique), 1)
                break
    return PlanStep(
        question=(f"{base}；请同时计算对比期之间的变化额绝对值（不是百分比）。"),
        purpose="补齐变化额绝对值",
    )


def _net_gmv_followup(steps: list[PlanStep]) -> PlanStep:
    base = steps[0].question.rstrip("。？? ")[:300]
    return PlanStep(
        question=(f"{base}；同时返回退款金额和净 GMV（GMV - 退款金额）。"),
        purpose="补齐净 GMV 比较基础",
    )


def _evidence_appendix(results: list[tuple[PlanStep, AgentOutcome]]) -> str:
    lines = ["证据明细："]
    for index, (step, outcome) in enumerate(results, start=1):
        if outcome.status != "success" or not outcome.columns:
            continue
        columns = [column.name for column in outcome.columns]
        lines.append(f"{index}. {step.question}")
        selected = _select_rows(outcome.rows, columns, 8)
        for row in selected:
            pairs = [
                f"{columns[i]}={_format_cell(value, columns[i])}"
                for i, value in enumerate(row)
                if i < len(columns)
            ]
            lines.append("- " + "；".join(pairs))
        if outcome.row_count > 8:
            lines.append(f"（共 {outcome.row_count} 行，列出关键 {len(selected)} 行）")
    return "\n".join(lines) if len(lines) > 1 else ""


def _fallback_answer(results: list[tuple[PlanStep, AgentOutcome]]) -> str:
    answered = [(step, outcome) for step, outcome in results if outcome.answer]
    lines = [f"已完成 {len(answered)} 项查询。"]
    for step, outcome in answered:
        lines.append(f"- {step.question}：{outcome.answer}")
    lines.append(
        "口径说明：以上基于 2025 年数据和语义层指标定义，可能未覆盖外部因素；"
        "建议下一步按渠道、品类和退款原因继续下钻核对。"
    )
    return "\n".join(lines)


class MultiAgentRunner:
    """Planner + Observer + Synthesis around the governed single agent."""

    def __init__(
        self,
        single: SingleAgentRunner,
        *,
        llm: LlmClient | None = None,
    ) -> None:
        self.single = single
        self.llm = llm or single.llm
        self.settings = single.settings
        self.executor: ReadOnlyExecutor = single.executor
        self.catalog = single.catalog
        self.tools = single.tools

    async def run(
        self,
        question: str,
        user: UserContext,
        *,
        request_id: str,
        conversation_id: str | None = None,
        agent_run_id: uuid.UUID | None = None,
        data_source_id: uuid.UUID | None = None,
        retriever: RagRetriever | None = None,
        history: list[dict[str, Any]] | None = None,
        memories: list[MemorySnippet] | None = None,
        emit: EventEmitter | None = None,
    ) -> AgentOutcome:
        started = time.perf_counter()
        emitter = emit or _noop_emit
        history = history or []
        accessible = self.catalog.accessible_metrics(user.roles)
        metric_labels = {name: spec.display_name for name, spec in accessible.items()}
        if not should_use_multi(question, history, metric_labels):
            return await self._delegate(
                question,
                user,
                request_id=request_id,
                conversation_id=conversation_id,
                agent_run_id=agent_run_id,
                data_source_id=data_source_id,
                retriever=retriever,
                history=history,
                memories=memories,
                emit=emitter,
            )

        kind = _kind(question, history)
        await self._status(emitter, "planning", "正在拆解业务问题与所需证据")
        planner_started = time.perf_counter()
        planner_source = "llm"
        planner_called = False
        history_followup = _history_reason_followup(question, history)
        template = (
            build_template_plan(
                question,
                history,
                accessible,
                self.catalog.bundle.glossary,
            )
            if history_followup is None and self.settings.multi_agent_plan_templates
            else None
        )
        if history_followup is not None:
            plan = PlanResult(
                route="multi",
                reasoning=(
                    "carry the resolved dimension from the previous turn into the reason query"
                ),
                steps=[history_followup],
            )
            plan_response = LlmResponse(
                content="{}",
                model=getattr(self.llm, "name", "unknown"),
            )
            planner_source = "history_followup"
        elif template is not None:
            plan = _plan_from_template(template)
            plan_response = LlmResponse(
                content="{}",
                model=getattr(self.llm, "name", "unknown"),
            )
            planner_source = "template"
        else:
            planner_messages = build_planner_messages(
                question,
                history_text=_history_text(history),
                metric_catalog=render_metric_catalog(accessible),
                dimensions=", ".join(
                    sorted({dim for spec in accessible.values() for dim in spec.dimensions})
                ),
                glossary_text=_glossary_text(
                    self.catalog, question + " " + _history_text(history), user.roles
                ),
            )
            plan: PlanResult | None = None
            plan_response: LlmResponse | None = None
            last_error: Exception | None = None
            # Provider hiccups and truncated JSON are common enough to justify
            # one retry; the deterministic fallback remains the last resort.
            for attempt in range(2):
                try:
                    candidate_response = await self.llm.complete(
                        planner_messages,
                        json_mode=True,
                        max_tokens=_PLANNER_MAX_TOKENS,
                        extra_body={"thinking": {"type": "disabled"}},
                    )
                    candidate_plan = PlanResult.model_validate(
                        parse_json_object(candidate_response.content)
                    )
                except (AppError, ValidationError) as exc:
                    last_error = exc
                    if attempt == 0:
                        logger.warning(
                            "planner failed; retrying once",
                            extra={"extra_fields": {"error": getattr(exc, "message", str(exc))}},
                        )
                    continue
                plan = candidate_plan
                plan_response = candidate_response
                planner_called = True
                break
            if plan is None or plan_response is None:
                planner_source = "fallback"
                logger.warning(
                    "planner failed twice; using deterministic fallback plan",
                    extra={
                        "extra_fields": {"error": getattr(last_error, "message", str(last_error))}
                    },
                )
                if kind not in {_KIND_ATTR, _KIND_TRADEOFF}:
                    return await self._delegate(
                        question,
                        user,
                        request_id=request_id,
                        conversation_id=conversation_id,
                        agent_run_id=agent_run_id,
                        data_source_id=data_source_id,
                        retriever=retriever,
                        history=history,
                        memories=memories,
                        emit=emitter,
                    )
                plan = PlanResult(
                    route="multi",
                    reasoning="planner unavailable; answer the original question once",
                    steps=[PlanStep(question=question, purpose="直接分析原问题")],
                )
                plan_response = LlmResponse(
                    content="{}",
                    model=getattr(self.llm, "name", "unknown"),
                )
        planner_ms = int((time.perf_counter() - planner_started) * 1000)

        steps = _sanitize_steps(
            plan.steps,
            limit=self.settings.multi_agent_max_subqueries,
        )
        if plan.route == "single" and not steps and kind not in {_KIND_ATTR, _KIND_TRADEOFF}:
            return await self._delegate(
                question,
                user,
                request_id=request_id,
                conversation_id=conversation_id,
                agent_run_id=agent_run_id,
                data_source_id=data_source_id,
                retriever=retriever,
                history=history,
                memories=memories,
                emit=emitter,
            )
        if not steps:
            if kind in {_KIND_ATTR, _KIND_TRADEOFF}:
                steps = [PlanStep(question=question, purpose="直接回答原问题")]
            else:
                return await self._delegate(
                    question,
                    user,
                    request_id=request_id,
                    conversation_id=conversation_id,
                    agent_run_id=agent_run_id,
                    data_source_id=data_source_id,
                    retriever=retriever,
                    history=history,
                    memories=memories,
                    emit=emitter,
                )

        await self._status(emitter, "planned", f"已拆解为 {len(steps)} 个只读子问题")
        subqueries_started = time.perf_counter()
        results = await self._run_steps(
            steps,
            user,
            request_id=request_id,
            conversation_id=conversation_id,
            agent_run_id=agent_run_id,
            data_source_id=data_source_id,
            retriever=retriever,
            history=history,
            memories=memories,
            emit=emitter,
            start_index=0,
            kind=kind,
        )
        subqueries_ms = int((time.perf_counter() - subqueries_started) * 1000)

        if not any(outcome.status == "success" for _, outcome in results):
            return await self._delegate(
                question,
                user,
                request_id=request_id,
                conversation_id=conversation_id,
                agent_run_id=agent_run_id,
                data_source_id=data_source_id,
                retriever=retriever,
                history=history,
                memories=memories,
                emit=emitter,
            )

        observer_started = time.perf_counter()
        await self._status(emitter, "observing", "正在检查证据是否足够")
        observed = self._observe(
            question,
            history=history,
            results=results,
            kind=kind,
        )
        observer_ms = int((time.perf_counter() - observer_started) * 1000)
        followups = _sanitize_steps(
            observed.followups,
            limit=self.settings.multi_agent_max_followups,
        )
        if followups:
            followup_started = time.perf_counter()
            followup_results = await self._run_steps(
                followups,
                user,
                request_id=request_id,
                conversation_id=conversation_id,
                agent_run_id=agent_run_id,
                data_source_id=data_source_id,
                retriever=retriever,
                history=history,
                memories=memories,
                emit=emitter,
                start_index=len(steps),
                kind=kind,
            )
            subqueries_ms += int((time.perf_counter() - followup_started) * 1000)
            results.extend(followup_results)

        if not any(outcome.status == "success" for _, outcome in results):
            return await self._delegate(
                question,
                user,
                request_id=request_id,
                conversation_id=conversation_id,
                agent_run_id=agent_run_id,
                data_source_id=data_source_id,
                retriever=retriever,
                history=history,
                memories=memories,
                emit=emitter,
            )

        record_subqueries(len(results))
        await self._status(emitter, "synthesizing", "正在综合证据并生成结论")
        synthesis_started = time.perf_counter()
        synthesis_response = await self._synthesize(
            question,
            history=history,
            results=results,
        )
        synthesis_ms = int((time.perf_counter() - synthesis_started) * 1000)
        answer = (synthesis_response.content or "").strip()
        if not answer:
            answer = _fallback_answer(results)
        appendix = _evidence_appendix(results)
        if appendix and appendix not in answer:
            answer = f"{answer}\n\n{appendix}"

        latency_ms = int((time.perf_counter() - started) * 1000)
        outcome = self._compose_outcome(
            question,
            results,
            answer=answer,
            planner_response=plan_response,
            synthesis_response=synthesis_response,
            planner_called=planner_called,
            planner_source=planner_source,
            planner_ms=planner_ms,
            observer_ms=observer_ms,
            synthesis_ms=synthesis_ms,
            subqueries_ms=subqueries_ms,
            latency_ms=latency_ms,
        )
        await emitter(AgentEvent(event="message", data={"content": answer}))
        logger.info(
            "multi-agent run finished",
            extra={
                "extra_fields": {
                    "status": outcome.status,
                    "plan_source": planner_source,
                    "sub_questions": len(results),
                    "latency_ms": latency_ms,
                }
            },
        )
        return outcome

    async def _delegate(
        self,
        question: str,
        user: UserContext,
        **kwargs: Any,
    ) -> AgentOutcome:
        """Use the original single agent unchanged for simple/ambiguous questions."""
        return await self.single.run(question, user, **kwargs)

    async def _run_steps(
        self,
        steps: list[PlanStep],
        user: UserContext,
        *,
        request_id: str,
        conversation_id: str | None,
        agent_run_id: uuid.UUID | None,
        data_source_id: uuid.UUID | None,
        retriever: RagRetriever | None,
        history: list[dict[str, Any]],
        memories: list[MemorySnippet],
        emit: EventEmitter,
        start_index: int,
        kind: QuestionKind,
    ) -> list[tuple[PlanStep, AgentOutcome]]:
        """Run independent sub-questions concurrently, bounded by a semaphore."""
        if not steps:
            return []
        concurrency = max(1, self.settings.multi_agent_max_parallel)
        await self._status(
            emit,
            "executing",
            f"并行执行 {len(steps)} 个只读子问题（并发 {min(concurrency, len(steps))}）",
        )
        semaphore = asyncio.Semaphore(concurrency)

        async def run_one(
            offset: int,
            step: PlanStep,
        ) -> tuple[int, PlanStep, AgentOutcome]:
            async with semaphore:
                await self._status(
                    emit,
                    "executing",
                    f"子问题 {offset + 1}/{len(steps)} 开始：{step.question}",
                )
                try:
                    outcome = await self._run_sub_question(
                        step,
                        user,
                        request_id=request_id,
                        conversation_id=conversation_id,
                        agent_run_id=agent_run_id,
                        data_source_id=data_source_id,
                        retriever=retriever,
                        history=history,
                        memories=memories,
                        emit=emit,
                        index=start_index + offset,
                        retry_on_failure=kind in {_KIND_ATTR, _KIND_TRADEOFF},
                    )
                except Exception:  # noqa: BLE001 - one sub-question must not kill the run
                    logger.exception(
                        "sub-question failed unexpectedly",
                        extra={"extra_fields": {"question": step.question}},
                    )
                    outcome = AgentOutcome(
                        question=step.question,
                        status="error",
                        error=AgentErrorInfo(code=5000, message="sub-question failed"),
                    )
                return offset, step, outcome

        gathered = await asyncio.gather(
            *(run_one(offset, step) for offset, step in enumerate(steps))
        )
        gathered.sort(key=lambda item: item[0])
        return [(step, outcome) for _offset, step, outcome in gathered]

    async def _run_sub_question(
        self,
        step: PlanStep,
        user: UserContext,
        *,
        request_id: str,
        conversation_id: str | None,
        agent_run_id: uuid.UUID | None,
        data_source_id: uuid.UUID | None,
        retriever: RagRetriever | None,
        history: list[dict[str, Any]],
        memories: list[MemorySnippet],
        emit: EventEmitter,
        index: int,
        retry_on_failure: bool = False,
    ) -> AgentOutcome:
        async def forward(event: AgentEvent) -> None:
            # Intermediate messages/clarifications are suppressed; the final
            # synthesis answer is the only assistant message the user sees.
            if event.event in {"sql", "table", "citation"}:
                await emit(event)

        precomputed = _precomputed_intent(step)
        outcome = await self.single.run(
            step.question,
            user,
            request_id=f"{request_id}:sub{index + 1}",
            conversation_id=conversation_id,
            agent_run_id=agent_run_id,
            data_source_id=data_source_id,
            retriever=retriever,
            history=history,
            memories=memories,
            emit=forward,
            precomputed_intent=precomputed,
        )
        if retry_on_failure and outcome.status in {"error", "clarify", "refused"}:
            # Business-analysis sub-questions occasionally hit a model/provider
            # hiccup or an over-eager clarification. One retry is bounded and
            # still goes through intent + guard + execution.
            await self._status(emit, "executing", f"子问题未返回数据，重试：{step.question}")
            retry = await self.single.run(
                step.question,
                user,
                request_id=f"{request_id}:sub{index + 1}r",
                conversation_id=conversation_id,
                agent_run_id=agent_run_id,
                data_source_id=data_source_id,
                retriever=retriever,
                history=history,
                memories=memories,
                emit=forward,
                precomputed_intent=precomputed,
            )
            if retry.status == "success":
                return retry
        return outcome

    def _observe(
        self,
        question: str,
        *,
        history: list[dict[str, Any]],
        results: list[tuple[PlanStep, AgentOutcome]],
        kind: QuestionKind,
    ) -> ObserverResult:
        """Deterministic evidence check; no LLM call unless we add a follow-up.

        The planner already enforces the business evidence rules. This check
        covers the remaining mechanical gaps: failed sub-questions, a missing
        amount delta and a missing net GMV basis.
        """
        successes = [outcome for _step, outcome in results if outcome.status == "success"]
        if not successes:
            return ObserverResult(
                sufficient=False,
                missing=["没有成功的只读查询"],
            )

        missing: list[str] = []
        failed = [step.question for step, outcome in results if outcome.status != "success"]
        if failed:
            missing.append("未完成的子问题：" + "；".join(failed[:3]))

        steps = [step for step, _outcome in results]
        followups: list[PlanStep] = []
        if _needs_amount_delta(question, history, results):
            followups.append(_delta_followup(steps))
            missing.append("缺少变化额绝对值")
        if _needs_net_gmv(question, history, results):
            followups.append(_net_gmv_followup(steps))
            missing.append("缺少净 GMV 比较基础")
        if _needs_scale_baseline(question, history, results):
            followups.append(_scale_followup(steps))
            missing.append("缺少 GMV/订单规模基线")
        reason_cross = _needs_reason_cross(question, results, history)
        if reason_cross is not None:
            dimension, top, step = reason_cross
            followups.append(_reason_cross_followup(dimension, top, step))
            missing.append("缺少目标维度内的退款原因")
        for step, outcome in results:
            if outcome.status == "success" and _needs_period_split(step, outcome):
                followups.append(_period_split_followup(step))
                missing.append("驱动的对比期被汇总成单行")
                break
        prior_quarter = _needs_prior_quarter(question, history, results)
        if prior_quarter is not None:
            followups.append(_prior_quarter_followup(steps, prior_quarter))
            missing.append("缺少上一季度对比基准")

        # `kind` is accepted to keep the observer contract stable; the evidence
        # checks above already differentiate attribution/trade-off questions.
        _ = kind
        return ObserverResult(
            sufficient=not missing,
            missing=missing[:4],
            followups=followups,
        )

    async def _synthesize(
        self,
        question: str,
        *,
        history: list[dict[str, Any]],
        results: list[tuple[PlanStep, AgentOutcome]],
    ) -> LlmResponse:
        try:
            return await self.llm.complete(
                build_synthesis_messages(
                    question,
                    history_text=_history_text(history),
                    evidence_text=_evidence_text(results, max_rows=8),
                ),
                json_mode=False,
                max_tokens=_SYNTHESIS_MAX_TOKENS,
            )
        except AppError as exc:
            logger.warning(
                "synthesis failed; using deterministic evidence summary",
                extra={"extra_fields": {"error": exc.message}},
            )
            return LlmResponse(
                content=_fallback_answer(results),
                model=self.single.llm.name if hasattr(self.single.llm, "name") else "unknown",
            )

    async def _status(self, emit: EventEmitter, stage: str, message: str) -> None:
        await emit(AgentEvent(event="status", data={"stage": stage, "message": message}))

    def _compose_outcome(
        self,
        question: str,
        results: list[tuple[PlanStep, AgentOutcome]],
        *,
        answer: str,
        planner_response: LlmResponse,
        synthesis_response: LlmResponse,
        planner_called: bool,
        planner_source: str,
        planner_ms: int,
        observer_ms: int,
        synthesis_ms: int,
        subqueries_ms: int,
        latency_ms: int,
    ) -> AgentOutcome:
        successful = [
            (step, outcome)
            for step, outcome in results
            if outcome.status == "success" and outcome.answer is not None
        ]
        primary = max(
            (outcome for _step, outcome in successful),
            key=lambda item: (item.row_count, item.latency_ms),
            default=successful[-1][1] if successful else results[-1][1],
        )
        tables: list[str] = []
        citations: list[Any] = []
        seen_citations: set[tuple[str, str]] = set()
        stage_timings: dict[str, int] = {
            "observer": observer_ms,
            "synthesis_llm": synthesis_ms,
            "subqueries_wall": subqueries_ms,
        }
        if planner_called:
            stage_timings["plan_llm"] = planner_ms
        else:
            stage_timings[f"plan_{planner_source}"] = planner_ms
        prompt_tokens = (
            planner_response.usage.prompt_tokens + synthesis_response.usage.prompt_tokens
        )
        completion_tokens = (
            planner_response.usage.completion_tokens + synthesis_response.usage.completion_tokens
        )
        llm_calls = 1 + (1 if planner_called else 0)
        step_count = 3
        for _step, outcome in results:
            for table in outcome.tables:
                if table not in tables:
                    tables.append(table)
            for citation in outcome.citations:
                key = (citation.source_type, citation.source_id)
                if key not in seen_citations:
                    seen_citations.add(key)
                    citations.append(citation)
            for stage, elapsed in outcome.stage_timings.items():
                if stage == "total":
                    continue
                stage_timings[stage] = stage_timings.get(stage, 0) + elapsed
            prompt_tokens += outcome.prompt_tokens
            completion_tokens += outcome.completion_tokens
            llm_calls += outcome.llm_calls
            step_count += outcome.step_count
        stage_timings["total"] = latency_ms
        return AgentOutcome(
            question=question,
            status="success" if successful else "error",
            answer=answer,
            sql=primary.sql,
            tables=tables,
            columns=primary.columns,
            rows=primary.rows,
            row_count=primary.row_count,
            truncated=any(outcome.truncated for _step, outcome in results),
            limit_applied=primary.limit_applied,
            citations=citations[:8],
            model=synthesis_response.model or primary.model,
            prompt_version=MULTI_PROMPT_VERSION,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            llm_calls=llm_calls,
            step_count=step_count,
            latency_ms=latency_ms,
            stage_timings=stage_timings,
        )
