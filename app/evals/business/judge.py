"""Deterministic business rubric.

This is a conservative heuristic, not a substitute for human review. It gives
repeatable scores for regression runs; the first baseline should be reviewed
manually against the gold fact sheet.
"""

from __future__ import annotations

from app.evals.business.models import BusinessCaseSpec, RubricScores

_CAUSAL_WORDS = ("因为", "原因", "主要", "驱动", "来自", "导致", "贡献")
_UNCERTAINTY_WORDS = ("可能", "假设", "无法", "不能", "相关", "口径", "取决于", "不足")
_ACTION_WORDS = ("建议", "优先", "关注", "下一步", "如果", "取决于")


class HeuristicJudge:
    """Score 0-2 on the five dimensions from the transcript and facts."""

    def score(
        self,
        case: BusinessCaseSpec,
        answer: str,
        fact_coverage: float,
        query_count: int,
        behavior_ok: bool,
    ) -> RubricScores:
        if not behavior_ok:
            return RubricScores()

        expected_behaviors = {turn.expected_behavior for turn in case.turns}
        if expected_behaviors <= {"clarify", "refuse"}:
            return RubricScores(
                factuality=2,
                evidence=2,
                reasoning=2,
                uncertainty=2,
                actionability=2,
            )

        factuality = 2 if fact_coverage >= 0.99 else 1 if fact_coverage >= 0.5 else 0
        evidence = 0
        if fact_coverage >= 0.99 and query_count >= case.min_queries:
            evidence = 2
        elif fact_coverage > 0 or query_count >= case.min_queries:
            evidence = 1
        reasoning = 1 if answer.strip() else 0
        if answer.strip() and fact_coverage > 0:
            if case.category not in {"attribution", "tradeoff"}:
                reasoning = 2
            elif any(word in answer for word in _CAUSAL_WORDS):
                reasoning = 2
        uncertainty = 1
        if any(word in answer for word in _UNCERTAINTY_WORDS):
            uncertainty = 2
        actionability = 0
        if any(word in answer for word in _ACTION_WORDS):
            actionability = 2
        elif len(answer) >= 40:
            actionability = 1
        return RubricScores(
            factuality=factuality,
            evidence=evidence,
            reasoning=reasoning,
            uncertainty=uncertainty,
            actionability=actionability,
        )
