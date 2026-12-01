"""SQL generators used by the evaluation harness.

Phase 1 deliberately ships no LLM generator: the gold-replay generator proves
the runner, guard, executor and result comparison work end to end. Phase 2 adds
an LLM-backed generator behind the same protocol.
"""

from __future__ import annotations

from typing import Protocol

from app.evals.models import EvalCaseSpec


class SqlGenerator(Protocol):
    """Turns an eval case into candidate SQL (or None when clarification is needed)."""

    name: str

    def generate(self, case: EvalCaseSpec) -> str | None: ...


class GoldSqlGenerator:
    """Replay the gold SQL. This is a test harness generator, not NL2SQL."""

    name = "gold_sql_replay"

    def generate(self, case: EvalCaseSpec) -> str | None:
        if case.category in {"ambiguity", "unsupported"}:
            return None
        return case.expected_sql


class StaticSqlGenerator:
    """Return SQL from a fixed mapping; used to test failure paths."""

    name = "static_sql"

    def __init__(self, sql_by_case: dict[str, str | None]) -> None:
        self._sql_by_case = sql_by_case

    def generate(self, case: EvalCaseSpec) -> str | None:
        if case.case_key in self._sql_by_case:
            return self._sql_by_case[case.case_key]
        return None
