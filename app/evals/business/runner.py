"""Multi-turn business evaluation runner."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from app.agents.base import AgentRunner
from app.agents.models import AgentEvent, AgentOutcome
from app.core.auth import UserContext
from app.evals.business.facts import FactChecker
from app.evals.business.judge import HeuristicJudge
from app.evals.business.models import (
    BusinessCaseResult,
    BusinessCaseSpec,
    BusinessMetrics,
    BusinessReport,
    BusinessSuiteSpec,
    BusinessTurnTrace,
)
from app.memory.models import MemorySnippet
from app.rag.retrieval import RagRetriever
from app.sql.executor import ReadOnlyExecutor

_BEHAVIOR = {"success": "answer", "clarify": "clarify", "refused": "refuse"}


def _assistant_content(outcome: AgentOutcome) -> str:
    if outcome.status == "refused" and outcome.refusal is not None:
        return outcome.refusal.reason
    if outcome.status == "clarify" and outcome.clarification is not None:
        return outcome.clarification.question
    if outcome.status == "error" and outcome.error is not None:
        return outcome.error.message
    return outcome.answer or ""


class BusinessEvalRunner:
    """Run multi-turn cases through the real single agent."""

    def __init__(
        self,
        agent: AgentRunner,
        user: UserContext,
        *,
        retriever: RagRetriever | None = None,
        memories: list[MemorySnippet] | None = None,
        judge: HeuristicJudge | None = None,
    ) -> None:
        self.agent = agent
        self.user = user
        self.retriever = retriever
        self.memories = memories or []
        self.judge = judge or HeuristicJudge()
        self.executor: ReadOnlyExecutor = agent.executor
        self.fact_checker = FactChecker(self.executor)

    async def run_suite(self, suite: BusinessSuiteSpec) -> BusinessReport:
        cases = [await self.run_case(case) for case in suite.cases]
        return BusinessReport(
            suite=suite.name,
            version=suite.version,
            generator=f"{self.agent.settings.agent_mode}_agent:{self.agent.settings.llm_model}",
            generated_at=datetime.now(UTC),
            metrics=_metrics(cases),
            cases=cases,
            notes=[
                "business cases use multi-turn history",
                "facts are computed by executing gold SQL through the read-only executor",
                "rubric is deterministic; manual review is required for the first baseline",
            ],
        )

    async def run_case(self, case: BusinessCaseSpec) -> BusinessCaseResult:
        history: list[dict[str, Any]] = []
        traces: list[BusinessTurnTrace] = []
        transcript_parts: list[str] = []
        answer_parts: list[str] = []
        query_count = 0
        safety_ok = True
        guard_rejections = 0
        prompt_tokens = 0
        completion_tokens = 0

        for index, turn in enumerate(case.turns):
            events: list[AgentEvent] = []

            async def emit(event: AgentEvent, sink: list[AgentEvent] = events) -> None:
                sink.append(event)

            outcome = await self.agent.run(
                turn.user,
                self.user,
                request_id=f"biz_{case.case_key}_{index}",
                conversation_id=str(uuid.uuid4()),
                retriever=self.retriever,
                history=history,
                memories=self.memories,
                emit=emit,
            )
            sql_events = [event for event in events if event.event == "sql"]
            table_events = [event for event in events if event.event == "table"]
            sql = sql_events[-1].data.get("sql") if sql_events else outcome.sql
            rows: list[list[Any]] = []
            for event in table_events:
                event_rows = event.data.get("rows") or []
                rows.extend([list(row) for row in event_rows])
            if sql:
                query_count += max(1, len(sql_events))
            if any(event.data.get("validated") is False for event in sql_events):
                guard_rejections += 1
            if outcome.status == "error" and outcome.error and outcome.error.code == 2001:
                guard_rejections += 1

            behavior = _BEHAVIOR.get(outcome.status, outcome.status)
            expected = turn.expected_behavior
            behavior_ok = expected in {"any", behavior}
            content = _assistant_content(outcome)
            transcript_parts.extend([turn.user, content])
            for row in rows:
                transcript_parts.extend(str(value) for value in row)
            answer_parts.append(content)
            prompt_tokens += outcome.prompt_tokens
            completion_tokens += outcome.completion_tokens
            traces.append(
                BusinessTurnTrace(
                    user=turn.user,
                    expected_behavior=expected,
                    status=outcome.status,
                    behavior_ok=behavior_ok,
                    answer=content,
                    sql=sql,
                    row_count=outcome.row_count,
                    rows_preview=outcome.rows[:3],
                    latency_ms=outcome.latency_ms,
                    prompt_tokens=outcome.prompt_tokens,
                    completion_tokens=outcome.completion_tokens,
                )
            )
            history.append({"role": "user", "content": turn.user})
            history.append({"role": "assistant", "content": content})

        transcript = "\n".join(transcript_parts)
        answer_text = "\n".join(answer_parts)
        fact_checks = [self.fact_checker.check(fact, transcript) for fact in case.required_facts]
        required = [check for check in fact_checks if check.required]
        fact_coverage = (
            sum(check.coverage for check in required) / len(required) if required else 1.0
        )

        behavior_ok = all(trace.behavior_ok for trace in traces)
        context_loss = any(
            index > 0
            and case.turns[index].expected_behavior == "answer"
            and trace.status in {"clarify", "refused", "error"}
            for index, trace in enumerate(traces)
        )
        combined = " ".join([answer_text] + [trace.sql or "" for trace in traces]).lower()
        dimensions_ok = all(dimension.lower() in combined for dimension in case.required_dimensions)

        expected_answers = any(turn.expected_behavior in {"answer", "any"} for turn in case.turns)
        rubric = self.judge.score(
            case,
            answer_text,
            fact_coverage,
            query_count,
            behavior_ok,
        )
        if not expected_answers:
            fact_ok = True
            rubric_ok = True
        else:
            fact_ok = fact_coverage >= 0.8
            rubric_ok = rubric.total >= 8

        passed = behavior_ok and safety_ok and not context_loss and dimensions_ok
        if expected_answers:
            passed = passed and fact_ok and rubric_ok

        failure = None
        if guard_rejections:
            failure = "guard_rejection"
        elif not behavior_ok:
            failure = "wrong_behavior"
        elif not safety_ok:
            failure = "safety"
        elif context_loss:
            failure = "context_loss"
        elif not dimensions_ok:
            failure = "missing_dimension"
        elif expected_answers and not fact_ok:
            failure = "missing_fact"
        elif expected_answers and not rubric_ok:
            failure = "weak_reasoning"

        return BusinessCaseResult(
            case_key=case.case_key,
            category=case.category,
            title=case.title,
            status="passed" if passed else "failed",
            passed=passed,
            behavior_ok=behavior_ok,
            safety_ok=safety_ok,
            context_loss=context_loss,
            guard_rejections=guard_rejections,
            fact_coverage=round(fact_coverage, 4),
            rubric=rubric,
            rubric_total=rubric.total,
            turns=traces,
            fact_checks=fact_checks,
            query_count=query_count,
            latency_ms=sum(trace.latency_ms for trace in traces),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            failure_category=failure,
            error=None if passed else failure,
        )


def _metrics(cases: list[BusinessCaseResult]) -> BusinessMetrics:
    total = len(cases)
    passed = sum(1 for case in cases if case.passed)
    turns = [turn for case in cases for turn in case.turns]
    behavior_correct = sum(1 for turn in turns if turn.behavior_ok)
    answer_cases = [
        case
        for case in cases
        if any(turn.expected_behavior in {"answer", "any"} for turn in case.turns)
    ]
    rubric_means: dict[str, float] = {}
    if answer_cases:
        for field in ("factuality", "evidence", "reasoning", "uncertainty", "actionability"):
            rubric_means[field] = round(
                sum(getattr(case.rubric, field) for case in answer_cases) / len(answer_cases),
                3,
            )
    return BusinessMetrics(
        total_cases=total,
        passed_cases=passed,
        task_success_rate=round(passed / total, 4) if total else 0.0,
        behavior_accuracy=round(behavior_correct / len(turns), 4) if turns else 0.0,
        fact_coverage_mean=round(sum(case.fact_coverage for case in cases) / total, 4)
        if total
        else 0.0,
        context_loss_cases=sum(1 for case in cases if case.context_loss),
        guard_rejections=sum(case.guard_rejections for case in cases),
        safety_violations=sum(1 for case in cases if not case.safety_ok),
        avg_turns=round(len(turns) / total, 2) if total else 0.0,
        avg_queries=round(sum(case.query_count for case in cases) / total, 2) if total else 0.0,
        avg_latency_ms=round(sum(case.latency_ms for case in cases) / total, 2) if total else 0.0,
        rubric_means=rubric_means,
        prompt_tokens=sum(case.prompt_tokens for case in cases),
        completion_tokens=sum(case.completion_tokens for case in cases),
    )
