"""Deterministic plan templates for common business-analysis questions.

The templates are deliberately conservative: if a slot cannot be filled with
confidence, they return None and the LLM Planner handles the question. Every
generated step still goes through the governed single-agent SQL path.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Literal

from app.semantic.models import GlossaryTermSpec, MetricSpec

_GROWTH_WORDS = ("增长", "下降", "质量")
_ASSIGN_WORDS = ("为什么", "原因", "下降", "增长", "主要", "拆", "对比", "相比")
_TRADEOFF_WORDS = ("影响更大", "值得", "质量", "权衡", "应该", "优先", "更好")
_FOLLOWUP_WORDS = ("那", "呢", "按", "拆", "只看", "也", "一起", "它")
_RELATIVE_WORDS = ("本月", "上月", "最近", "本周", "上周", "今年", "去年", "昨天", "今天")

_DIM_WORDS = (
    ("退款原因", "refund_reason"),
    ("渠道类型", "channel_type"),
    ("用户等级", "user_level"),
    ("品类", "category"),
    ("品牌", "brand"),
    ("商品", "product"),
    ("省份", "province"),
    ("区域", "region"),
    ("大区", "region"),
    ("渠道", "channel"),
    ("月份", "month"),
    ("季度", "quarter"),
    ("日期", "date"),
    ("月", "month"),
    ("年", "year"),
)
_DIM_LABELS = {
    "channel": "渠道",
    "category": "品类",
    "brand": "品牌",
    "product": "商品",
    "refund_reason": "退款原因",
    "channel_type": "渠道类型",
    "user_level": "用户等级",
    "region": "区域",
    "province": "省份",
    "month": "月",
    "quarter": "季度",
    "year": "年",
    "date": "日期",
}
_TIME_DIMS = {"month", "quarter", "year", "date"}
_METRIC_ALIASES = {
    "老客": "old_user_gmv",
    "新客": "new_user_gmv",
}
_Q_MAP = {"一": 1, "二": 2, "三": 3, "四": 4}
_QUARTER_DATES = {
    1: ((1, 1), (3, 31)),
    2: ((4, 1), (6, 30)),
    3: ((7, 1), (9, 30)),
    4: ((10, 1), (12, 31)),
}


@dataclass(frozen=True)
class Period:
    start: date
    end: date
    label: str
    kind: Literal["month", "quarter", "year"]

    def as_range(self) -> dict[str, str]:
        return {"start": self.start.isoformat(), "end": self.end.isoformat()}


@dataclass(frozen=True)
class TemplateStep:
    question: str
    intent: str
    metrics: tuple[str, ...]
    period: Period
    dimensions: tuple[str, ...] = ()


@dataclass(frozen=True)
class TemplatePlan:
    steps: tuple[TemplateStep, ...]
    reason: str


def build_template_plan(
    question: str,
    history: list[dict[str, str]],
    metrics: dict[str, MetricSpec],
    glossary: list[GlossaryTermSpec],
) -> TemplatePlan | None:
    """Return a deterministic plan for a common pattern, or None."""
    if any(word in question for word in _RELATIVE_WORDS):
        return None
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
        return None
    if "最多" in question and not causal:
        return None
    periods = _extract_periods(question) or _history_periods(history)
    if not periods:
        return None
    entities = _entities(question, glossary, metrics)

    if history and any(word in question for word in _FOLLOWUP_WORDS):
        followup = _followup_plan(question, history, metrics, periods, entities)
        if followup is not None:
            return followup
    if any(word in question for word in _TRADEOFF_WORDS):
        return _tradeoff_plan(question, history, metrics, periods, entities)
    if any(word in question for word in _ASSIGN_WORDS):
        return _attribution_plan(question, history, metrics, periods, entities)
    return None


def _attribution_plan(
    question: str,
    history: list[dict[str, str]],
    metrics: dict[str, MetricSpec],
    periods: list[Period],
    entities: list[str],
) -> TemplatePlan | None:
    if "原因" in question and "品类" in question and "退款" in question:
        # "top refund category and its reason" needs the category from data;
        # leave that join to the LLM planner.
        return None
    names = _match_metrics(question, metrics) or _history_metrics(history, metrics)
    if not names:
        return None
    if "gmv" in names or "GMV" in question:
        names = _extend(names, metrics, ("order_count", "aov"))
    if "退款" in question:
        names = _extend(names, metrics, ("refund_amount", "refund_rate"))
    names = names[:4]
    dims = _dimensions(question, metrics, names)
    if not dims and "gmv" in names:
        dims = ["channel"]
    if "退款" in question and not dims:
        dims = ["refund_reason"]
    dims = _supported_dims(dims, metrics, names)

    periods = _with_prior_period(periods, question)
    steps: list[TemplateStep] = []
    if "refund_rate" in names:
        for period in periods[:2]:
            steps.append(
                _step(
                    _question(period, entities, [], names, metrics, overall=True),
                    "metric_query",
                    names,
                    period,
                    (),
                )
            )
        compare_breakdown = any(
            token in question
            for token in ("对比", "相比", "增加最多", "下降最多", "增长最多", "变化最多")
        )
        breakdown_periods = periods[:2] if compare_breakdown else [periods[-1]]
        for period in breakdown_periods:
            for dim in dims[:2]:
                steps.append(
                    _step(
                        _question(period, entities, [dim], names, metrics),
                        "comparison",
                        names,
                        period,
                        (dim,),
                    )
                )
    else:
        for period in periods[:2]:
            if dims:
                steps.append(
                    _step(
                        _question(period, entities, dims, names, metrics),
                        "comparison",
                        names,
                        period,
                        tuple(dims),
                    )
                )
            else:
                steps.append(
                    _step(
                        _question(period, entities, [], names, metrics, overall=True),
                        "metric_query",
                        names,
                        period,
                        (),
                    )
                )
    if not steps:
        return None
    return TemplatePlan(tuple(steps[:4]), "attribution template")


def _tradeoff_plan(
    question: str,
    history: list[dict[str, str]],
    metrics: dict[str, MetricSpec],
    periods: list[Period],
    entities: list[str],
) -> TemplatePlan | None:
    names = _match_metrics(question, metrics) or _history_metrics(history, metrics)
    if not names:
        return None
    if "gmv" in names or "GMV" in question:
        names = _extend(names, metrics, ("order_count", "aov"))
    if "订单" in question:
        names = _extend(names, metrics, ("order_count",))
    if "老客" in question and "old_user_order_count" in metrics:
        names = [name for name in names if name != "order_count"]
        names = _extend(names, metrics, ("old_user_order_count",))
    if "新客" in question and "new_user_order_count" in metrics:
        names = [name for name in names if name != "order_count"]
        names = _extend(names, metrics, ("new_user_order_count",))
    if "退款" in question:
        names = _extend(names, metrics, ("refund_amount", "refund_rate"))
    if "退款" in question and any(
        token in question for token in ("值得", "继续投", "影响更大", "优先", "应该", "投入")
    ):
        # A refund-rate trade-off needs the GMV/order scale, not just the rate.
        names = _extend(names, metrics, ("gmv", "order_count"))
    names = names[:4]
    dims = _dimensions(question, metrics, names)
    if not dims and ("渠道" in question or len(entities) >= 2):
        dims = ["channel"]
    if not dims and entities and any(name in names for name in ("aov", "order_count")):
        dims = ["channel"]
    dims = _supported_dims(dims, metrics, names)

    periods = _with_prior_quarter(periods, question)
    steps: list[TemplateStep] = []
    for period in periods[:2]:
        is_new_user = "new_user_gmv" in names
        step_dims = () if is_new_user else tuple(dims)
        steps.append(
            _step(
                _question(
                    period,
                    entities,
                    list(step_dims),
                    names,
                    metrics,
                    overall=is_new_user,
                    net_gmv=("gmv" in names and "退款" in question and "影响更大" in question),
                    include_entity=not (step_dims and "channel" in step_dims),
                ),
                "comparison" if step_dims else "metric_query",
                names,
                period,
                step_dims,
            )
        )
    return TemplatePlan(tuple(steps), "tradeoff template")


def _followup_plan(
    question: str,
    history: list[dict[str, str]],
    metrics: dict[str, MetricSpec],
    periods: list[Period],
    entities: list[str],
) -> TemplatePlan | None:
    if "它" in question and not entities:
        history_entity = _history_entity(history)
        if history_entity is None:
            return None
        entities = [history_entity]
    current = _match_metrics(question, metrics)
    previous = _history_metrics(history, metrics)
    names = current or previous
    if not names:
        return None
    if "gmv" in names and any(token in question for token in ("为什么", "下降", "增长")):
        names = _extend(names, metrics, ("order_count", "aov"))
    dims = _dimensions(question, metrics, names) or _history_dimensions(history, metrics, names)
    dims = _supported_dims(dims, metrics, names)
    periods = _with_prior_quarter(periods, question)
    steps: list[TemplateStep] = []
    for period in periods[:2]:
        if dims:
            if len(periods) == 1:
                steps.append(
                    _step(
                        _question(period, entities, [], names, metrics, overall=True),
                        "metric_query",
                        names,
                        period,
                        (),
                    )
                )
            steps.append(
                _step(
                    _question(period, entities, dims, names, metrics),
                    "comparison",
                    names,
                    period,
                    tuple(dims),
                )
            )
        else:
            steps.append(
                _step(
                    _question(period, entities, [], names, metrics, overall=True),
                    "metric_query",
                    names,
                    period,
                    (),
                )
            )
    if not steps:
        return None
    return TemplatePlan(tuple(steps[:4]), "followup template")


def _step(
    question: str,
    intent: str,
    metrics: list[str],
    period: Period,
    dimensions: tuple[str, ...],
) -> TemplateStep:
    return TemplateStep(
        question=question[:400],
        intent=intent,
        metrics=tuple(metrics),
        period=period,
        dimensions=dimensions,
    )


def _question(
    period: Period,
    entities: list[str],
    dimensions: list[str],
    names: list[str],
    metrics: dict[str, MetricSpec],
    *,
    overall: bool = False,
    net_gmv: bool = False,
    include_entity: bool = True,
) -> str:
    labels = "、".join(metrics[name].display_name for name in names if name in metrics)
    entity = entities[0] if entities and include_entity else ""
    scope = f"各{'、'.join(_DIM_LABELS.get(dim, dim) for dim in dimensions)}" if dimensions else ""
    if overall:
        scope = "整体"
    prefix = f"{period.label}{entity}"
    if scope:
        text = f"{prefix}{scope}的{labels}分别是多少？"
    else:
        text = f"{prefix}的{labels}分别是多少？"
    if net_gmv:
        text = text.rstrip("？") + "；并计算净 GMV（GMV - 退款金额）。"
    return text


def _extend(names: list[str], metrics: dict[str, MetricSpec], extras: tuple[str, ...]) -> list[str]:
    result = list(names)
    for name in extras:
        if name in metrics and name not in result:
            result.append(name)
    return result


def _match_metrics(text: str, metrics: dict[str, MetricSpec]) -> list[str]:
    lowered = text.lower()
    candidates: list[tuple[int, str, str]] = []
    for name, spec in metrics.items():
        for label in (spec.display_name, name):
            if label and label.lower() in lowered:
                candidates.append((len(label), name, label.lower()))
    for alias, name in _METRIC_ALIASES.items():
        if name in metrics and alias in text:
            candidates.append((len(alias), name, alias.lower()))
    candidates.sort(reverse=True)
    result: list[str] = []
    consumed = lowered
    for _length, name, label in candidates:
        if name in result or label not in consumed:
            continue
        result.append(name)
        consumed = consumed.replace(label, "")
    return result[:4]


def _history_entity(history: list[dict[str, str]]) -> str | None:
    """Recover the category/channel named in the previous answer, if any."""
    for message in reversed(history):
        if message.get("role") != "assistant":
            continue
        content = str(message.get("content", ""))
        for key in ("category_name", "channel_name", "brand_name", "product_name"):
            match = re.search(rf"{key}\s*=\s*([^；;\n]+)", content)
            if match:
                value = match.group(1).strip()
                if value:
                    return value
    return None


def _history_metrics(
    history: list[dict[str, str]],
    metrics: dict[str, MetricSpec],
) -> list[str]:
    for message in reversed(history):
        if message.get("role") != "user":
            continue
        found = _match_metrics(str(message.get("content", "")), metrics)
        if found:
            return found
    return []


def _dimensions(text: str, metrics: dict[str, MetricSpec], names: list[str]) -> list[str]:
    found: list[str] = []
    for word, dim in _DIM_WORDS:
        if dim in _TIME_DIMS:
            continue
        if word in text and dim not in found:
            found.append(dim)
    supported = set()
    for name in names:
        supported.update(metrics[name].dimensions if name in metrics else [])
    return [dim for dim in found if dim in supported]


def _history_dimensions(
    history: list[dict[str, str]],
    metrics: dict[str, MetricSpec],
    names: list[str],
) -> list[str]:
    for message in reversed(history):
        if message.get("role") != "user":
            continue
        found = _dimensions(str(message.get("content", "")), metrics, names)
        if found:
            return found
    return []


def _supported_dims(dims: list[str], metrics: dict[str, MetricSpec], names: list[str]) -> list[str]:
    supported = set()
    for name in names:
        supported.update(metrics[name].dimensions if name in metrics else [])
    return [dim for dim in dims if dim in supported][:2]


def _entities(
    text: str,
    glossary: list[GlossaryTermSpec],
    metrics: dict[str, MetricSpec],
) -> list[str]:
    lowered = text.lower()
    metric_terms = {
        label.lower()
        for metric_name, spec in metrics.items()
        for label in (spec.display_name, metric_name)
    }
    dimension_terms = set(_DIM_LABELS.values())
    result: list[str] = []
    for term in glossary:
        if term.term.lower() in metric_terms or term.term in dimension_terms:
            continue
        if term.term.lower() in lowered or any(
            synonym and synonym.lower() in lowered for synonym in term.synonyms
        ):
            if term.term not in result:
                result.append(term.term)
    return sorted(result, key=len, reverse=True)


def _extract_periods(text: str, default_year: int = 2025) -> list[Period]:
    quarters: list[Period] = []
    for match in re.finditer(
        r"(?:(20\d{2})\s*年?\s*)?(?:第([一二三四])季度|[Qq]([1-4]))",
        text,
    ):
        year = int(match.group(1) or default_year)
        quarter = _Q_MAP.get(match.group(2) or "") or int(match.group(3) or 0)
        if 1 <= quarter <= 4:
            (sm, sd), (em, ed) = _QUARTER_DATES[quarter]
            quarters.append(
                Period(
                    date(year, sm, sd),
                    date(year, em, ed),
                    f"{year}年第{quarter}季度",
                    "quarter",
                )
            )
    if quarters:
        return _unique_periods(quarters)

    months: list[Period] = []
    for match in re.finditer(r"(?:(20\d{2})\s*年\s*)?(\d{1,2})\s*月", text):
        year = int(match.group(1) or default_year)
        month = int(match.group(2))
        if 1 <= month <= 12:
            start = date(year, month, 1)
            end = date(year + (month // 12), (month % 12) + 1, 1)
            months.append(Period(start, end - timedelta(days=1), f"{year}年{month}月", "month"))
    if months:
        return _unique_periods(months)

    year_match = re.search(r"(20\d{2})\s*年", text)
    if year_match:
        year = int(year_match.group(1))
        return [Period(date(year, 1, 1), date(year, 12, 31), f"{year}年", "year")]
    return []


def _unique_periods(periods: list[Period]) -> list[Period]:
    seen = set()
    result = []
    for period in sorted(periods, key=lambda item: item.start):
        key = (period.start, period.end)
        if key not in seen:
            seen.add(key)
            result.append(period)
    return result


def _history_periods(history: list[dict[str, Any]]) -> list[Period]:
    for message in reversed(history):
        if message.get("role") != "user":
            continue
        periods = _extract_periods(str(message.get("content", "")))
        if periods:
            return periods
    return []


def latest_history_period(history: list[dict[str, Any]]) -> Period | None:
    """Return the most recent user period, if one was mentioned."""
    periods = _history_periods(history)
    return periods[0] if periods else None


def _with_prior_period(periods: list[Period], question: str) -> list[Period]:
    if len(periods) != 1 or periods[0].kind != "month":
        return periods
    if not any(word in question for word in ("上升", "下降")):
        return periods
    current = periods[0]
    month = current.start.month - 1
    year = current.start.year
    if month == 0:
        return periods
    start = date(year, month, 1)
    end = date(year + (month // 12), (month % 12) + 1, 1)
    prior = Period(start, end - timedelta(days=1), f"{year}年{month}月", "month")
    return [prior, current]


def _with_prior_quarter(periods: list[Period], question: str) -> list[Period]:
    if not any(word in question for word in _GROWTH_WORDS):
        return periods
    if len(periods) != 1 or periods[0].kind != "quarter":
        return periods
    current = periods[0]
    quarter = (current.start.month - 1) // 3 + 1
    if quarter <= 1:
        return periods
    prior_q = quarter - 1
    (sm, sd), (em, ed) = _QUARTER_DATES[prior_q]
    prior = Period(
        date(current.start.year, sm, sd),
        date(current.start.year, em, ed),
        f"{current.start.year}年第{prior_q}季度",
        "quarter",
    )
    return [prior, current]
