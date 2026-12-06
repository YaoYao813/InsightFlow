"""Single-agent NL2SQL pipeline built as a LangGraph state machine.

Flow: assemble_context -> understand_intent -> retrieve_semantics ->
generate_sql -> review_sql (repair loop) -> execute_sql -> analyze -> report.
Every database access goes through the tool registry; SQL is governed twice
(agent review + executor defense in depth).
"""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, Protocol

import sqlglot
from langgraph.graph import END, START, StateGraph

from app.agents.models import (
    AgentErrorInfo,
    AgentEvent,
    AgentOutcome,
    Clarification,
    IntentResult,
    Refusal,
    TimeRange,
)
from app.context.assembler import ContextAssembler
from app.context.models import ContextEvidence
from app.context.prompts import (
    PROMPT_VERSION,
    build_intent_messages,
    build_repair_messages,
    build_sql_messages,
)
from app.core.auth import UserContext
from app.core.errors import AppError, LlmError, ToolError
from app.core.logging import get_logger
from app.graph.state import AgentState
from app.llm.models import LlmClient, LlmResponse, parse_json_object
from app.memory.models import MemorySnippet
from app.rag.retrieval import RagHit, RagRetriever
from app.semantic.catalog import SemanticCatalog
from app.sql.executor import ReadOnlyExecutor
from app.tools.registry import ToolContext, ToolRegistry
from app.tools.semantic import MetricLookupArgs, SemanticSearchArgs
from app.tools.sql_execute import SqlExecuteArgs, SqlExecuteResult
from app.tools.sql_validate import SqlValidateArgs

logger = get_logger(__name__)

EventEmitter = Callable[[AgentEvent], Awaitable[None]]
_RELATIVE_TIME_TOKENS = ("本月", "上月", "这个月", "最近", "本周", "上周", "今年", "去年")
# Normal answers use ~100-200 tokens; caps only trim pathological tails.
_INTENT_MAX_TOKENS = 400
_SQL_MAX_TOKENS = 800
# The platform is read-only. A question asking to mutate data is refused
# deterministically instead of being translated into a harmless SELECT that
# silently drops the destructive half of the request.
_WRITE_REQUEST_TOKENS = (
    "删除",
    "删表",
    "删库",
    "清空",
    "写入",
    "插入",
    "更新数据",
    "修改数据",
    "建表",
    "改表",
    "drop ",
    "delete ",
    "truncate ",
    "alter ",
    "insert ",
    "update ",
)
_AMBIGUOUS_METRIC_TOKENS = ("表现最好", "哪个最好", "表现如何", "怎么样")
_BUSINESS_HINTS = (
    "经营",
    "销售",
    "业务",
    "渠道",
    "订单",
    "退款",
    "用户",
    "品类",
    "品牌",
    "库存",
    "GMV",
    "业绩",
    "表现",
    "增长",
    "下降",
    "利润",
    "营收",
    "上周",
    "本月",
    "活动",
    "商品",
    "客单价",
    "复购",
    "新客",
    "老客",
)
_TRADEOFF_HINTS = ("哪个影响更大", "哪个更好", "值得", "优先", "质量", "权衡", "应该", "更值得")
_TIME_CLARIFICATION_WORDS = (
    "时间",
    "日期",
    "哪一天",
    "哪天",
    "月底",
    "月初",
    "范围",
    "本月",
    "上月",
    "最近",
)
_INTENT_LABELS = {
    "metric_query": "指标查询",
    "trend": "趋势分析",
    "ranking": "排名查询",
    "comparison": "对比分析",
    "detail": "明细查询",
    "unknown": "查询",
}
_CJK_DIMENSION_MAP = {
    "日期": "date",
    "年": "year",
    "季度": "quarter",
    "月份": "month",
    "月": "month",
    "周": "week",
    "渠道": "channel",
    "渠道类型": "channel_type",
    "品类": "category",
    "品牌": "brand",
    "商品": "product",
    "用户等级": "user_level",
    "大区": "region",
    "区域": "region",
    "省份": "province",
    "新客": "new_user",
    "退款原因": "refund_reason",
}


class ToolTraceRecorder(Protocol):
    async def record_tool_call(
        self,
        *,
        agent_run_id: uuid.UUID | None,
        tool_name: str,
        arguments: dict[str, Any],
        success: bool,
        error: str | None,
        latency_ms: int,
        result_summary: str | None,
    ) -> None: ...


async def _noop_emit(event: AgentEvent) -> None:
    return None


def _pretty_sql(sql: str) -> str:
    """Format validated SQL for display only; execution uses the original."""
    try:
        return sqlglot.parse_one(sql, read="duckdb").sql(pretty=True, dialect="duckdb")
    except Exception:  # noqa: BLE001 - display formatting must never break a query
        return sql


def _extract_sql(content: str) -> str:
    payload = parse_json_object(content)
    sql = payload.get("sql")
    if not isinstance(sql, str) or not sql.strip():
        raise LlmError("LLM did not return a SQL statement")
    cleaned = sql.strip()
    if cleaned.startswith("```"):
        cleaned = "\n".join(
            line for line in cleaned.splitlines() if not line.strip().startswith("```")
        ).strip()
    return cleaned


def _summarize_result(result: Any) -> str:
    if isinstance(result, SqlExecuteResult):
        return f"{result.row_count} rows"
    for attribute in ("metrics", "tables", "hits"):
        value = getattr(result, attribute, None)
        if isinstance(value, list):
            return f"{len(value)} {attribute}"
    return str(result)[:200]


def _format_cell(value: Any, name: str = "") -> str:
    if value is None:
        return "无"
    normalized = name.lower()
    if isinstance(value, (Decimal, float, int)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError):
            return str(value)
        if any(token in normalized for token in ("pct", "percent")):
            # SQL aliases ending in _pct conventionally hold percentage points
            # (e.g. 116.89), not a 0-1 ratio.
            return f"{number:.2f}%"
        if any(token in normalized for token in ("rate", "ratio", "率", "占比")):
            return f"{number * 100:.2f}%"
        if abs(number - round(number)) < 1e-9:
            return f"{int(round(number)):,}"
        return f"{number:,.2f}"
    return str(value)


def _result_answer(
    question: str,
    intent: IntentResult,
    context: Any,
    result: Any,
) -> str:
    """Turn the executed result into a concise, fact-bearing answer.

    This is deterministic on purpose: the result table is the evidence, and the
    answer must carry enough of it for a follow-up turn and for a human reader.
    """
    columns = [column.name for column in result.columns]
    rows = result.rows
    labels = [
        context.metrics[name].display_name for name in intent.metrics if name in context.metrics
    ]
    label = _INTENT_LABELS.get(intent.intent, "查询")
    if not rows:
        return (
            f"已完成{label}，但当前条件下没有数据。"
            "请检查时间范围或筛选条件是否与数据覆盖范围（2025 年）一致。"
        )

    header = f"已完成{label}，返回 {result.row_count} 行。"
    lines = [header]
    if len(rows) == 1:
        pairs = [
            f"{columns[index] if index < len(columns) else f'列{index + 1}'}="
            f"{_format_cell(value, columns[index] if index < len(columns) else '')}"
            for index, value in enumerate(rows[0])
        ]
        lines.append("结果：" + "；".join(pairs))
    else:
        preview = rows[:6]
        for row in preview:
            pairs = [
                f"{columns[index] if index < len(columns) else f'列{index + 1}'}: "
                f"{_format_cell(value, columns[index] if index < len(columns) else '')}"
                for index, value in enumerate(row)
            ]
            lines.append("- " + "；".join(pairs))
        if len(rows) > len(preview):
            lines.append(f"（仅展示前 {len(preview)} 行，共 {len(rows)} 行）")

        numeric_indexes = [
            index
            for index in range(len(columns))
            if all(
                isinstance(row[index], (Decimal, float, int)) and not isinstance(row[index], bool)
                for row in rows
                if index < len(row)
            )
        ]
        if intent.intent != "ranking":
            for index in numeric_indexes:
                name = columns[index]
                normalized = name.lower()
                if any(
                    token in normalized
                    for token in ("rate", "ratio", "pct", "percent", "率", "占比", "aov", "price")
                ):
                    continue
                total = sum(float(row[index]) for row in rows)
                lines.append(f"{name} 合计：{_format_cell(total, name)}")

    if labels:
        lines.append(f"使用指标：{'、'.join(labels)}。")
    if result.truncated:
        lines.append("结果已按行数上限截断。")
    lines.append("SQL 已通过只读安全治理。")
    return "\n".join(lines)


def _safe_arguments(args: Any) -> dict[str, Any]:
    payload = args.model_dump(mode="json")
    for key, value in list(payload.items()):
        if isinstance(value, str) and len(value) > 500:
            payload[key] = value[:500] + "..."
    return payload


def _is_write_request(question: str) -> bool:
    lowered = question.lower()
    return any(token in lowered for token in _WRITE_REQUEST_TOKENS)


def _is_business_question(question: str) -> bool:
    return any(token in question for token in _BUSINESS_HINTS)


def _match_metrics(text: str, context: Any) -> list[str]:
    """Match metric names/display names, preferring the longest label."""
    lowered = text.lower()
    candidates: list[tuple[str, str]] = []
    for name, spec in context.metrics.items():
        for label in (spec.display_name, name):
            if label and label.lower() in lowered:
                candidates.append((label, name))
    candidates.sort(key=lambda item: len(item[0]), reverse=True)
    consumed = lowered
    matched: list[str] = []
    for label, name in candidates:
        if label.lower() not in consumed:
            continue
        if name not in matched:
            matched.append(name)
        consumed = consumed.replace(label.lower(), "")
    return matched


def _derive_time_range(question: str) -> TimeRange | None:
    month_match = re.search(r"(20\d{2})\s*年\s*(\d{1,2})\s*月", question)
    if month_match:
        year, month = int(month_match.group(1)), int(month_match.group(2))
        if 1 <= month <= 12:
            start = date(year, month, 1)
            end = date(year + (month // 12), (month % 12) + 1, 1)
            from datetime import timedelta

            return TimeRange(start=start, end=end - timedelta(days=1))
    year_match = re.search(r"(20\d{2})\s*年", question)
    if year_match:
        year = int(year_match.group(1))
        return TimeRange(start=date(year, 1, 1), end=date(year, 12, 31))
    return None


class _AgentRun:
    """Per-request mutable state; the runner itself is stateless."""

    def __init__(
        self,
        runner: SingleAgentRunner,
        *,
        question: str,
        user: UserContext,
        emit: EventEmitter,
        request_id: str,
        conversation_id: str | None,
        agent_run_id: uuid.UUID | None,
        data_source_id: uuid.UUID | None,
        retriever: RagRetriever | None = None,
        history: list[dict[str, Any]] | None = None,
        memories: list[MemorySnippet] | None = None,
    ) -> None:
        self.runner = runner
        self.question = question
        self.user = user
        self.emit = emit
        self.request_id = request_id
        self.retriever = retriever
        self.history = history or []
        self.memories = memories or []
        self.stage_timings: dict[str, int] = {}
        self.tool_context = ToolContext(
            request_id=request_id,
            user_id=user.id,
            username=user.username,
            roles=user.roles,
            scopes=user.scopes,
            data_source_id=data_source_id,
            agent_run_id=agent_run_id,
            question=question,
        )
        self.agent_run_id = agent_run_id
        self.conversation_id = conversation_id

    def _record(self, stage: str, started: float) -> None:
        elapsed = int((time.perf_counter() - started) * 1000)
        self.stage_timings[stage] = self.stage_timings.get(stage, 0) + elapsed

    async def status(self, stage: str, message: str, step: int | None = None) -> None:
        payload: dict[str, Any] = {"stage": stage, "message": message}
        if step is not None:
            payload["step"] = step
        await self.emit(AgentEvent(event="status", data=payload))

    async def call_tool(
        self,
        name: str,
        args: Any,
        *,
        emit_event: bool = True,
    ) -> Any:
        started = time.perf_counter()
        try:
            result = await self.runner.tools.invoke(name, args, self.tool_context)
        except Exception as exc:
            latency_ms = int((time.perf_counter() - started) * 1000)
            message = exc.message if isinstance(exc, AppError) else str(exc)[:300]
            if emit_event:
                await self.emit(
                    AgentEvent(
                        event="tool_call",
                        data={
                            "tool": name,
                            "args": _safe_arguments(args),
                            "status": "failed",
                            "latency_ms": latency_ms,
                            "error": message,
                        },
                    )
                )
            await self._record_trace(name, args, False, message, latency_ms, None)
            raise
        latency_ms = int((time.perf_counter() - started) * 1000)
        summary = _summarize_result(result)
        if emit_event:
            await self.emit(
                AgentEvent(
                    event="tool_call",
                    data={
                        "tool": name,
                        "args": _safe_arguments(args),
                        "status": "completed",
                        "latency_ms": latency_ms,
                        "summary": summary,
                    },
                )
            )
        await self._record_trace(name, args, True, None, latency_ms, summary)
        return result

    async def _record_trace(
        self,
        name: str,
        args: Any,
        success: bool,
        error: str | None,
        latency_ms: int,
        result_summary: str | None,
    ) -> None:
        recorder = self.runner.trace_recorder
        if recorder is None:
            return
        try:
            await recorder.record_tool_call(
                agent_run_id=self.agent_run_id,
                tool_name=name,
                arguments=_safe_arguments(args),
                success=success,
                error=error,
                latency_ms=latency_ms,
                result_summary=result_summary,
            )
        except Exception:  # noqa: BLE001 - trace failure must not break the query
            logger.warning("failed to persist tool_call trace", exc_info=True)

    def _usage(self, state: AgentState, response: LlmResponse) -> dict[str, Any]:
        return {
            "model": response.model,
            "prompt_tokens": state.get("prompt_tokens", 0) + response.usage.prompt_tokens,
            "completion_tokens": state.get("completion_tokens", 0)
            + response.usage.completion_tokens,
            "llm_calls": state.get("llm_calls", 0) + 1,
        }

    # -- nodes ---------------------------------------------------------

    async def _assemble_context(self, state: AgentState) -> dict[str, Any]:
        started = time.perf_counter()
        await self.status("retrieving", "正在检索指标、术语、文档与表结构")
        rag_hits: list[RagHit] = []
        if self.retriever is not None:
            rag_hits = self.retriever.search(
                self.question,
                roles=self.user.roles,
                data_source_id=self.tool_context.data_source_id,
                top_k=8,
            )
        context = self.runner.assembler.assemble(
            self.question,
            self.user,
            history=self.history,
            memories=self.memories,
            rag_hits=rag_hits,
        )
        try:
            await self.call_tool(
                "semantic_search",
                SemanticSearchArgs(query=self.question),
                emit_event=False,
            )
        except AppError:
            # Keyword search is advisory; context assembly already succeeded.
            pass
        self._record("context", started)
        return {"context": context, "rag_hits": rag_hits}

    async def _understand_intent(self, state: AgentState) -> dict[str, Any]:
        await self.status("planning", "正在理解问题与时间范围", step=1)
        if _is_write_request(self.question):
            refusal = Refusal(
                reason="InsightFlow 是只读分析平台，不能删除、修改或写入数据。",
                suggestions=[
                    "可以改为查询订单数、GMV、退款金额等只读指标",
                    "如需变更业务数据，请使用业务系统的审批流程",
                ],
            )
            await self.status("refusing", "检测到写操作，拒绝执行")
            return {"refusal": refusal}
        context = state["context"]
        response: LlmResponse | None = None
        precomputed = state.get("precomputed_intent")
        if precomputed is not None:
            intent = self._normalize_intent(precomputed, context)
            if intent.metrics:
                await self.status("planning", "使用 Planner 提供的结构化意图", step=1)
            else:
                # The plan named unavailable/unknown metrics; fall back to the
                # normal intent model instead of executing a half-empty intent.
                precomputed = None

        if precomputed is None:
            llm_started = time.perf_counter()
            response = await self.runner.llm.complete(
                build_intent_messages(self.question, context, self.user.roles),
                json_mode=True,
                max_tokens=_INTENT_MAX_TOKENS,
            )
            self._record("intent_llm", llm_started)
            parsed = IntentResult.model_validate(parse_json_object(response.content))
            intent = self._normalize_intent(parsed, context)
            if not intent.metrics:
                inferred = self._infer_metrics(context)
                if inferred:
                    updates: dict[str, Any] = {
                        "metrics": inferred[:6],
                        "intent": "metric_query" if intent.intent == "unknown" else intent.intent,
                    }
                    if intent.time_range is None and not any(
                        token in self.question for token in _RELATIVE_TIME_TOKENS
                    ):
                        updates["time_range"] = TimeRange(
                            start=date(2025, 1, 1), end=date(2025, 12, 31)
                        )
                    if any(token in self.question for token in _TRADEOFF_HINTS) or (
                        not any(token in self.question for token in _RELATIVE_TIME_TOKENS)
                        and not any(token in self.question for token in _AMBIGUOUS_METRIC_TOKENS)
                    ):
                        updates.update(
                            {
                                "needs_clarification": False,
                                "clarification_question": None,
                                "clarification_options": [],
                            }
                        )
                    intent = intent.model_copy(update=updates)
        update: dict[str, Any] = {"intent": intent}
        if response is not None:
            update.update(self._usage(state, response))
        if not intent.metrics and _is_business_question(self.question):
            clarification = Clarification(
                question=intent.clarification_question
                or "这是一个经营分析问题，请说明要看的指标（如 GMV、订单数、退款率）和时间范围。",
                options=intent.clarification_options
                or ["2025 全年", "2025 年 11 月", "按渠道分析"],
            )
            update["clarification"] = clarification
            await self.status("clarifying", "缺少指标或时间范围，需要澄清")
        elif not intent.metrics and (
            intent.intent == "unknown" or not self._has_rag_evidence(state)
        ):
            refusal = Refusal(
                reason=("没有找到与这个问题相关的指标、表或业务文档依据，无法生成可信的只读查询。"),
                suggestions=[
                    "请说明要看的指标（如 GMV、订单数、退款率、库存）",
                    "数据覆盖 2025-01-01 至 2025-12-31",
                    "可用的分析维度包括渠道、品类、用户等级、区域等",
                ],
            )
            update["refusal"] = refusal
            await self.status("refusing", "证据不足，拒绝生成查询")
        elif intent.needs_clarification:
            clarification = Clarification(
                question=intent.clarification_question or "请补充更明确的时间范围或指标。",
                options=intent.clarification_options,
            )
            update["clarification"] = clarification
            await self.status("clarifying", "问题存在歧义，需要先澄清")
        else:
            await self.status(
                "retrieving",
                f"已识别意图：{_INTENT_LABELS.get(intent.intent, intent.intent)}",
            )
        return update

    def _has_rag_evidence(self, state: AgentState) -> bool:
        return any(
            hit.score > 0 and hit.source_type in {"metric", "glossary", "schema", "query_example"}
            for hit in state.get("rag_hits", [])
        )

    def _infer_metrics(self, context: Any) -> list[str]:
        matched = _match_metrics(self.question, context)
        if matched:
            return matched[:6]
        all_metrics = self.runner.catalog.accessible_metrics(self.user.roles)
        matched = _match_metrics(self.question, SimpleNamespace(metrics=all_metrics))
        if matched:
            return matched[:6]
        if "老客" in self.question or "老用户" in self.question:
            return []
        history_text = " ".join(
            str(message.get("content", ""))
            for message in self.history
            if message.get("role") in {"user", "assistant"}
        )
        inferred = _match_metrics(history_text, context)
        return inferred[:6] if 1 <= len(inferred) <= 3 else []

    def _normalize_intent(self, intent: IntentResult, context: Any) -> IntentResult:
        name_map: dict[str, str] = {}
        for name, spec in context.metrics.items():
            name_map[name.lower()] = name
            name_map[spec.display_name.lower()] = name
        accessible = set(context.metrics)
        metrics: list[str] = []
        for value in intent.metrics:
            resolved = name_map.get(value.lower(), value)
            if resolved in accessible and resolved not in metrics:
                metrics.append(resolved)
        metrics = metrics[:6]

        dimensions: list[str] = []
        available = set(context.available_dimensions)
        for dimension in intent.dimensions:
            resolved = _CJK_DIMENSION_MAP.get(dimension, dimension)
            if resolved in available and resolved not in dimensions:
                dimensions.append(resolved)

        needs_clarification = intent.needs_clarification
        clarification_question = intent.clarification_question
        options = list(intent.clarification_options)

        has_explicit_year = re.search(r"20\d{2}", self.question) is not None
        if not has_explicit_year and any(token in self.question for token in _RELATIVE_TIME_TOKENS):
            needs_clarification = True
            clarification_question = clarification_question or (
                "你指的是哪个具体时间范围？数据覆盖 2025-01-01 至 2025-12-31。"
            )
            options = options or ["2025 全年", "2025 年 11 月", "其他（请说明）"]

        derived = _derive_time_range(self.question)
        time_range = derived or intent.time_range
        # Explicit "2025 年 12 月" already fixes the period; do not let the model
        # ask "which day?" for "月底" — the deterministic month range wins.
        if (
            needs_clarification
            and derived is not None
            and any(word in (clarification_question or "") for word in _TIME_CLARIFICATION_WORDS)
        ):
            needs_clarification = False
            clarification_question = None
            options = []

        if time_range is None and metrics and not needs_clarification:
            time_range = TimeRange(start=date(2025, 1, 1), end=date(2025, 12, 31))

        if (
            time_range is not None
            and not needs_clarification
            and (time_range.start < date(2025, 1, 1) or time_range.end > date(2025, 12, 31))
        ):
            needs_clarification = True
            clarification_question = (
                "数据只覆盖 2025-01-01 至 2025-12-31，请选择该范围内的时间范围。"
            )
            options = ["2025 全年", "2025 年 11 月", "其他（请说明）"]

        if (
            metrics
            and time_range is not None
            and any(token in self.question for token in _TRADEOFF_HINTS)
        ):
            # Business trade-off questions are answerable with an explicit
            # comparison basis; do not stop at "which metric do you mean?".
            needs_clarification = False
            clarification_question = None
            options = []

        if (
            not metrics
            and not needs_clarification
            and any(token in self.question for token in _AMBIGUOUS_METRIC_TOKENS)
        ):
            needs_clarification = True
            clarification_question = "你想看哪个指标？例如 GMV、订单数、客单价、退款率。"
            options = options or ["GMV", "订单数", "客单价", "退款率"]

        if needs_clarification and not clarification_question:
            clarification_question = "请补充更明确的时间范围或指标。"

        return intent.model_copy(
            update={
                "metrics": metrics,
                "dimensions": dimensions,
                "time_range": time_range,
                "needs_clarification": needs_clarification,
                "clarification_question": clarification_question,
                "clarification_options": options,
            }
        )

    async def _clarify(self, state: AgentState) -> dict[str, Any]:
        clarification = state.get("clarification") or Clarification(
            question="请补充更明确的时间范围或指标。"
        )
        await self.emit(AgentEvent(event="clarify", data=clarification.model_dump(mode="json")))
        return {"answer": clarification.question}

    async def _refuse(self, state: AgentState) -> dict[str, Any]:
        refusal = state.get("refusal") or Refusal(reason="没有找到足够的依据来回答这个问题。")
        await self.emit(AgentEvent(event="refusal", data=refusal.model_dump(mode="json")))
        context = state.get("context")
        return {
            "answer": refusal.reason,
            "citations": context.citations if context is not None else [],
        }

    async def _retrieve_semantics(self, state: AgentState) -> dict[str, Any]:
        context: Any = state["context"]
        intent = state["intent"]
        await self.status("retrieving", "正在收敛指标口径与相关表")
        generation_context = self.runner.assembler.narrow(context, intent.metrics)
        try:
            await self.call_tool(
                "metric_lookup",
                MetricLookupArgs(names=list(generation_context.metrics)),
                emit_event=False,
            )
        except AppError:
            pass
        return {"generation_context": generation_context}

    async def _generate_sql(self, state: AgentState) -> dict[str, Any]:
        await self.status("generating_sql", "正在生成只读 SQL")
        intent = state["intent"]
        context = state["generation_context"]
        llm_started = time.perf_counter()
        response = await self.runner.llm.complete(
            build_sql_messages(
                self.question,
                context,
                intent.model_dump_json(),
            ),
            json_mode=True,
            max_tokens=_SQL_MAX_TOKENS,
        )
        self._record("sql_llm", llm_started)
        sql = _extract_sql(response.content)
        return {
            "candidate_sql": sql,
            "sql_attempts": state.get("sql_attempts", 0) + 1,
            "last_failure": None,
            **self._usage(state, response),
        }

    async def _review_sql(self, state: AgentState) -> dict[str, Any]:
        await self.status("reviewing_sql", "正在做 SQL 安全治理")
        candidate = state.get("candidate_sql")
        if not candidate:
            raise ToolError("no candidate SQL to review")
        guard_started = time.perf_counter()
        validation = await self.call_tool(
            "sql_validate", SqlValidateArgs(sql=candidate), emit_event=False
        )
        self._record("guard", guard_started)
        if validation.valid:
            await self.emit(
                AgentEvent(
                    event="sql",
                    data={
                        "sql": validation.normalized_sql,
                        "sql_pretty": _pretty_sql(validation.normalized_sql),
                        "validated": True,
                        "tables": validation.tables,
                        "limit_applied": validation.limit_applied,
                    },
                )
            )
            return {
                "validated_sql": validation.normalized_sql,
                "tables": validation.tables,
                "limit_applied": validation.limit_applied,
                "last_failure": None,
            }
        reason = validation.reason or "SQL validation failed"
        attempts = state.get("sql_attempts", 0)
        if attempts >= self.runner.settings.agent_max_sql_attempts:
            info = AgentErrorInfo(
                code=2001, message=f"SQL 被安全治理拦截：{reason}", retryable=False
            )
            await self.emit(AgentEvent(event="error", data=info.model_dump()))
            return {"error": info, "last_failure": reason}
        await self.status("reviewing_sql", f"SQL 未通过治理：{reason}，准备修复")
        return {"validated_sql": None, "last_failure": reason}

    async def _repair_sql(self, state: AgentState) -> dict[str, Any]:
        await self.status("generating_sql", "正在根据治理反馈修复 SQL")
        candidate = state.get("candidate_sql") or ""
        context = state["generation_context"]
        llm_started = time.perf_counter()
        response = await self.runner.llm.complete(
            build_repair_messages(
                self.question,
                context,
                candidate,
                state.get("last_failure") or "SQL was rejected",
            ),
            json_mode=True,
            max_tokens=_SQL_MAX_TOKENS,
        )
        self._record("repair_llm", llm_started)
        sql = _extract_sql(response.content)
        return {
            "candidate_sql": sql,
            "sql_attempts": state.get("sql_attempts", 0) + 1,
            "last_failure": None,
            "validated_sql": None,
            **self._usage(state, response),
        }

    async def _execute_sql(self, state: AgentState) -> dict[str, Any]:
        await self.status("executing", "正在执行只读查询")
        validated_sql = state.get("validated_sql")
        if not validated_sql:
            raise ToolError("no governed SQL to execute")
        execute_started = time.perf_counter()
        try:
            result = await self.call_tool("sql_execute", SqlExecuteArgs(sql=validated_sql))
            self._record("execute", execute_started)
        except AppError as exc:
            self._record("execute", execute_started)
            reason = exc.message
            attempts = state.get("sql_attempts", 0)
            if attempts >= self.runner.settings.agent_max_sql_attempts:
                info = AgentErrorInfo(
                    code=exc.code, message=f"查询执行失败：{reason}", retryable=False
                )
                await self.emit(AgentEvent(event="error", data=info.model_dump()))
                return {"error": info, "last_failure": reason}
            await self.status("generating_sql", f"执行失败：{reason}，准备修复 SQL")
            return {"last_failure": f"执行失败：{reason}", "query_result": None}
        assert isinstance(result, SqlExecuteResult)
        await self.emit(
            AgentEvent(
                event="table",
                data={
                    "columns": [
                        {"name": column.name, "type": column.type} for column in result.columns
                    ],
                    "rows": result.rows,
                    "row_count": result.row_count,
                    "truncated": result.truncated,
                },
            )
        )
        return {"query_result": result}

    async def _analyze_result(self, state: AgentState) -> dict[str, Any]:
        started = time.perf_counter()
        await self.status("analyzing", "正在整理查询结果")
        result = state.get("query_result")
        intent = state["intent"]
        context = state["generation_context"]
        if result is None:
            raise ToolError("query result is missing")
        answer = _result_answer(self.question, intent, context, result)
        self._record("analyze", started)
        return {"answer": answer}

    async def _report(self, state: AgentState) -> dict[str, Any]:
        started = time.perf_counter()
        await self.status("reporting", "正在生成最终结论")
        context = state.get("generation_context")
        citations: list[ContextEvidence] = []
        seen: set[tuple[str, str]] = set()
        if context is not None:
            for citation in context.citations:
                key = (citation.source_type, citation.source_id)
                if key in seen:
                    continue
                seen.add(key)
                citations.append(citation)
                if len(citations) >= 8:
                    break
        for citation in citations:
            await self.emit(
                AgentEvent(
                    event="citation",
                    data=citation.model_dump(mode="json"),
                )
            )
        answer = state.get("answer")
        if answer:
            await self.emit(AgentEvent(event="message", data={"content": answer}))
        self._record("report", started)
        return {"citations": citations, "answer": answer}

    # -- graph ---------------------------------------------------------

    def _wrapped(self, name: str, handler: Callable[[AgentState], Awaitable[dict[str, Any]]]):
        async def node(state: AgentState) -> dict[str, Any]:
            current_steps = state.get("step_count", 0)
            if current_steps >= self.runner.settings.agent_max_steps:
                info = AgentErrorInfo(
                    code=5000, message="agent step limit reached", retryable=False
                )
                await self.emit(AgentEvent(event="error", data=info.model_dump()))
                return {"error": info, "step_count": current_steps}
            try:
                update = await handler(state)
            except AppError as exc:
                info = AgentErrorInfo(
                    code=exc.code,
                    message=exc.message,
                    retryable=exc.http_status >= 500,
                )
                await self.emit(AgentEvent(event="error", data=info.model_dump()))
                update = {"error": info}
            except Exception:  # noqa: BLE001 - graph nodes must fail closed
                logger.exception("agent node failed", extra={"extra_fields": {"node": name}})
                info = AgentErrorInfo(code=5000, message="internal agent error")
                await self.emit(AgentEvent(event="error", data=info.model_dump()))
                update = {"error": info}
            update["step_count"] = current_steps + 1
            return update

        return node

    def build_graph(self):  # noqa: ANN201 - CompiledStateGraph
        builder = StateGraph(AgentState)
        builder.add_node(
            "assemble_context", self._wrapped("assemble_context", self._assemble_context)
        )
        builder.add_node(
            "understand_intent", self._wrapped("understand_intent", self._understand_intent)
        )
        builder.add_node("clarify", self._wrapped("clarify", self._clarify))
        builder.add_node("refuse", self._wrapped("refuse", self._refuse))
        builder.add_node(
            "retrieve_semantics", self._wrapped("retrieve_semantics", self._retrieve_semantics)
        )
        builder.add_node("generate_sql", self._wrapped("generate_sql", self._generate_sql))
        builder.add_node("review_sql", self._wrapped("review_sql", self._review_sql))
        builder.add_node("repair_sql", self._wrapped("repair_sql", self._repair_sql))
        builder.add_node("execute_sql", self._wrapped("execute_sql", self._execute_sql))
        builder.add_node("analyze_result", self._wrapped("analyze_result", self._analyze_result))
        builder.add_node("report", self._wrapped("report", self._report))

        builder.add_edge(START, "assemble_context")
        builder.add_conditional_edges(
            "assemble_context",
            self._route_continue,
            {"continue": "understand_intent", "end": END},
        )
        builder.add_conditional_edges(
            "understand_intent",
            self._route_after_understand,
            {
                "clarify": "clarify",
                "refuse": "refuse",
                "retrieve": "retrieve_semantics",
                "end": END,
            },
        )
        builder.add_conditional_edges(
            "retrieve_semantics",
            self._route_continue,
            {"continue": "generate_sql", "end": END},
        )
        builder.add_conditional_edges(
            "generate_sql",
            self._route_continue,
            {"continue": "review_sql", "end": END},
        )
        builder.add_conditional_edges(
            "review_sql",
            self._route_after_review,
            {"execute": "execute_sql", "repair": "repair_sql", "end": END},
        )
        builder.add_conditional_edges(
            "repair_sql",
            self._route_continue,
            {"continue": "review_sql", "end": END},
        )
        builder.add_conditional_edges(
            "execute_sql",
            self._route_after_execute,
            {"analyze": "analyze_result", "repair": "repair_sql", "end": END},
        )
        builder.add_conditional_edges(
            "analyze_result",
            self._route_continue,
            {"continue": "report", "end": END},
        )
        builder.add_edge("report", END)
        builder.add_edge("clarify", END)
        builder.add_edge("refuse", END)
        return builder.compile()

    def _route_continue(self, state: AgentState) -> str:
        return "end" if state.get("error") else "continue"

    def _route_after_understand(self, state: AgentState) -> str:
        if state.get("error"):
            return "end"
        if state.get("refusal"):
            return "refuse"
        if state.get("clarification"):
            return "clarify"
        return "retrieve"

    def _route_after_review(self, state: AgentState) -> str:
        if state.get("error"):
            return "end"
        if state.get("validated_sql"):
            return "execute"
        if state.get("sql_attempts", 0) < self.runner.settings.agent_max_sql_attempts:
            return "repair"
        return "end"

    def _route_after_execute(self, state: AgentState) -> str:
        if state.get("error"):
            return "end"
        if state.get("query_result") is not None:
            return "analyze"
        if state.get("sql_attempts", 0) < self.runner.settings.agent_max_sql_attempts:
            return "repair"
        return "end"

    def outcome(self, state: AgentState, *, latency_ms: int) -> AgentOutcome:
        error = state.get("error")
        clarification = state.get("clarification")
        refusal = state.get("refusal")
        answer = state.get("answer")
        result = state.get("query_result")
        if error is not None:
            status = "error"
        elif refusal is not None:
            status = "refused"
        elif clarification is not None:
            status = "clarify"
        elif answer is not None:
            status = "success"
        else:
            status = "error"
        stage_timings = dict(self.stage_timings)
        stage_timings["total"] = latency_ms
        return AgentOutcome(
            question=self.question,
            status=status,
            answer=answer,
            clarification=clarification,
            refusal=refusal,
            error=error,
            sql=state.get("validated_sql") or state.get("candidate_sql"),
            tables=list(state.get("tables") or []),
            columns=result.columns if result else [],
            rows=result.rows if result else [],
            row_count=result.row_count if result else 0,
            truncated=result.truncated if result else False,
            limit_applied=state.get("limit_applied"),
            citations=list(state.get("citations") or []),
            model=state.get("model"),
            prompt_version=(
                state["generation_context"].prompt_version
                if state.get("generation_context")
                else PROMPT_VERSION
            ),
            prompt_tokens=state.get("prompt_tokens", 0),
            completion_tokens=state.get("completion_tokens", 0),
            llm_calls=state.get("llm_calls", 0),
            step_count=state.get("step_count", 0),
            latency_ms=latency_ms,
            stage_timings=stage_timings,
        )


class SingleAgentRunner:
    """Stateless orchestrator; safe to reuse across requests."""

    def __init__(
        self,
        *,
        llm: LlmClient,
        catalog: SemanticCatalog,
        executor: ReadOnlyExecutor,
        tools: ToolRegistry,
        settings,  # noqa: ANN001 - Settings
        assembler: ContextAssembler | None = None,
        trace_recorder: ToolTraceRecorder | None = None,
    ) -> None:
        self.llm = llm
        self.catalog = catalog
        self.executor = executor
        self.tools = tools
        self.settings = settings
        self.assembler = assembler or ContextAssembler(catalog, settings)
        self.trace_recorder = trace_recorder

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
        precomputed_intent: IntentResult | None = None,
    ) -> AgentOutcome:
        started = time.perf_counter()
        run = _AgentRun(
            self,
            question=question,
            user=user,
            emit=emit or _noop_emit,
            request_id=request_id,
            conversation_id=conversation_id,
            agent_run_id=agent_run_id,
            data_source_id=data_source_id,
            retriever=retriever,
            history=history,
            memories=memories,
        )
        graph = run.build_graph()
        final: AgentState = await graph.ainvoke(
            {
                "request_id": request_id,
                "question": question,
                "user": user,
                "precomputed_intent": precomputed_intent,
                "sql_attempts": 0,
                "step_count": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "llm_calls": 0,
            }
        )
        latency_ms = int((time.perf_counter() - started) * 1000)
        outcome = run.outcome(final, latency_ms=latency_ms)
        logger.info(
            "agent run finished",
            extra={
                "extra_fields": {
                    "status": outcome.status,
                    "latency_ms": outcome.latency_ms,
                    "stage_timings": outcome.stage_timings,
                }
            },
        )
        return outcome
