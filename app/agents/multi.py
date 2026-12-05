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

import re
import time
import uuid
from typing import Any, Literal

from pydantic import ConfigDict, Field, ValidationError

from app.agents.base import EventEmitter
from app.agents.models import AgentEvent, AgentOutcome
from app.agents.single import (
    SingleAgentRunner,
    _format_cell,
    _is_business_question,
    _is_write_request,
)
from app.context.multi_prompts import (
    MULTI_PROMPT_VERSION,
    build_observer_messages,
    build_planner_messages,
    build_synthesis_messages,
    render_metric_catalog,
)
from app.core.auth import UserContext
from app.core.errors import AppError
from app.core.logging import get_logger
from app.core.schemas import BaseSchema
from app.llm.models import LlmClient, LlmResponse, parse_json_object
from app.memory.models import MemorySnippet
from app.rag.retrieval import RagRetriever
from app.semantic.catalog import SemanticCatalog
from app.sql.executor import ReadOnlyExecutor

logger = get_logger(__name__)

_PLANNER_MAX_TOKENS = 700
_OBSERVER_MAX_TOKENS = 500
_SYNTHESIS_MAX_TOKENS = 700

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
        result.append(PlanStep(question=question, purpose=step.purpose.strip()[:300]))
        if len(result) >= limit:
            break
    return result


def _glossary_text(catalog: SemanticCatalog, text: str) -> str:
    lowered = text.lower()
    lines = []
    for term in catalog.bundle.glossary:
        if term.term.lower() in lowered or any(
            synonym and synonym.lower() in lowered for synonym in term.synonyms
        ):
            lines.append(f"- {term.term}：{term.definition}")
    return "\n".join(lines[:8])


def _evidence_text(
    results: list[tuple[PlanStep, AgentOutcome]],
    *,
    max_rows: int = 8,
) -> str:
    lines: list[str] = []
    for index, (step, outcome) in enumerate(results, start=1):
        lines.append(f"{index}. 子问题：{step.question}")
        if step.purpose:
            lines.append(f"   目的：{step.purpose}")
        lines.append(f"   状态：{outcome.status}")
        if outcome.answer:
            lines.append(f"   回答：{outcome.answer[:800]}")
        if outcome.sql:
            lines.append(f"   SQL：{outcome.sql[:600]}")
        if outcome.columns:
            columns = [column.name for column in outcome.columns]
            lines.append(f"   列：{', '.join(columns)}")
            for row in outcome.rows[:max_rows]:
                pairs = [
                    f"{columns[i]}={_format_cell(value, columns[i])}"
                    for i, value in enumerate(row)
                    if i < len(columns)
                ]
                lines.append("   - " + "；".join(pairs))
            if outcome.row_count > max_rows:
                lines.append(f"   （共 {outcome.row_count} 行，仅列出前 {max_rows} 行）")
    return "\n".join(lines)


def _needs_amount_delta(
    question: str,
    history: list[dict[str, Any]],
    results: list[tuple[PlanStep, AgentOutcome]],
) -> bool:
    """Detect a comparison answer that only carries levels or percentages.

    Business questions such as "which channel grew the most" need the absolute
    change as well. Prompts ask for it, but this deterministic check makes the
    evidence requirement reliable across model runs.
    """
    history_text = " ".join(str(message.get("content", "")) for message in history[-6:])
    text = f"{question} {history_text}"
    if not any(token in text for token in ("增长", "下降")):
        return False
    if not any(token in text for token in ("对比", "相比", "环比", "同比", "比 ")):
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


def _delta_followup(steps: list[PlanStep]) -> PlanStep:
    base = steps[0].question.rstrip("。？? ")[:340]
    return PlanStep(
        question=(f"{base}；请同时计算对比期之间的变化额绝对值（不是百分比）。"),
        purpose="补齐变化额绝对值",
    )


def _evidence_appendix(results: list[tuple[PlanStep, AgentOutcome]]) -> str:
    lines = ["证据明细："]
    for index, (step, outcome) in enumerate(results, start=1):
        if outcome.status != "success" or not outcome.columns:
            continue
        columns = [column.name for column in outcome.columns]
        lines.append(f"{index}. {step.question}")
        for row in outcome.rows[:5]:
            pairs = [
                f"{columns[i]}={_format_cell(value, columns[i])}"
                for i, value in enumerate(row)
                if i < len(columns)
            ]
            lines.append("- " + "；".join(pairs))
        if outcome.row_count > 5:
            lines.append(f"（共 {outcome.row_count} 行，仅展示前 5 行）")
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
        try:
            plan_response = await self.llm.complete(
                build_planner_messages(
                    question,
                    history_text=_history_text(history),
                    metric_catalog=render_metric_catalog(accessible),
                    dimensions=", ".join(
                        sorted({dim for spec in accessible.values() for dim in spec.dimensions})
                    ),
                    glossary_text=_glossary_text(
                        self.catalog, question + " " + _history_text(history)
                    ),
                ),
                json_mode=True,
                max_tokens=_PLANNER_MAX_TOKENS,
            )
            plan = PlanResult.model_validate(parse_json_object(plan_response.content))
        except (AppError, ValidationError) as exc:
            logger.warning(
                "planner failed; using deterministic fallback plan",
                extra={"extra_fields": {"error": getattr(exc, "message", str(exc))}},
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
        results: list[tuple[PlanStep, AgentOutcome]] = []
        for index, step in enumerate(steps):
            await self._status(
                emitter,
                "executing",
                f"正在执行子问题 {index + 1}/{len(steps)}：{step.question}",
            )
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
                emit=emitter,
                index=index,
                retry_on_failure=kind in {_KIND_ATTR, _KIND_TRADEOFF},
            )
            results.append((step, outcome))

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
        observed, observer_llm_response = await self._observe(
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
        if _needs_amount_delta(question, history, results):
            followups = _sanitize_steps(
                [*followups, _delta_followup(steps)],
                limit=self.settings.multi_agent_max_followups,
            )
        for index, step in enumerate(followups):
            await self._status(
                emitter,
                "executing",
                f"证据缺口，补充查询 {index + 1}/{len(followups)}：{step.question}",
            )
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
                emit=emitter,
                index=len(steps) + index,
                retry_on_failure=kind in {_KIND_ATTR, _KIND_TRADEOFF},
            )
            results.append((step, outcome))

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
            observer_llm_response=observer_llm_response,
            synthesis_response=synthesis_response,
            planner_ms=planner_ms,
            observer_ms=observer_ms,
            synthesis_ms=synthesis_ms,
            latency_ms=latency_ms,
        )
        await emitter(AgentEvent(event="message", data={"content": answer}))
        logger.info(
            "multi-agent run finished",
            extra={
                "extra_fields": {
                    "status": outcome.status,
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
            )
            if retry.status == "success":
                return retry
        return outcome

    async def _observe(
        self,
        question: str,
        *,
        history: list[dict[str, Any]],
        results: list[tuple[PlanStep, AgentOutcome]],
        kind: QuestionKind,
    ) -> tuple[ObserverResult, LlmResponse | None]:
        plan_text = "\n".join(
            f"{index}. {step.question}（{step.purpose or '无说明'}）"
            for index, (step, _outcome) in enumerate(results, start=1)
        )
        try:
            response = await self.llm.complete(
                build_observer_messages(
                    question,
                    history_text=_history_text(history),
                    plan_text=plan_text,
                    evidence_text=_evidence_text(results, max_rows=5),
                ),
                json_mode=True,
                max_tokens=_OBSERVER_MAX_TOKENS,
            )
            observed = ObserverResult.model_validate(parse_json_object(response.content))
        except (AppError, ValidationError):
            successes = [outcome for _step, outcome in results if outcome.status == "success"]
            minimum = 2 if kind in {_KIND_ATTR, _KIND_TRADEOFF} else 1
            return ObserverResult(sufficient=len(successes) >= minimum), None
        return (
            ObserverResult(
                sufficient=observed.sufficient,
                missing=observed.missing[:4],
                followups=observed.followups,
            ),
            response,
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
                    evidence_text=_evidence_text(results, max_rows=10),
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
        observer_llm_response: LlmResponse | None,
        synthesis_response: LlmResponse,
        planner_ms: int,
        observer_ms: int,
        synthesis_ms: int,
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
            "plan_llm": planner_ms,
            "observe_llm": observer_ms,
            "synthesis_llm": synthesis_ms,
        }
        prompt_tokens = (
            planner_response.usage.prompt_tokens + synthesis_response.usage.prompt_tokens
        )
        completion_tokens = (
            planner_response.usage.completion_tokens + synthesis_response.usage.completion_tokens
        )
        if observer_llm_response is not None:
            prompt_tokens += observer_llm_response.usage.prompt_tokens
            completion_tokens += observer_llm_response.usage.completion_tokens
        llm_calls = 2 + (1 if observer_llm_response is not None else 0)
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
