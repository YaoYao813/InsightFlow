"""Gold-fact execution and deterministic transcript matching."""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from app.evals.business.models import BusinessFact, FactCheckResult
from app.sql.executor import ReadOnlyExecutor

_NUMBER_RE = re.compile(r"-?\d[\d,]*(?:\.\d+)?%?")
_PERCENT_RE = re.compile(r"%\s*$")


def _plain(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _text(value: Any) -> str:
    return str(value or "").strip().lower().replace(" ", "")


def _numbers(text: str) -> list[float]:
    values: list[float] = []
    for match in _NUMBER_RE.findall(text):
        is_percent = bool(_PERCENT_RE.search(match))
        cleaned = match.replace(",", "").rstrip("%")
        try:
            number = float(cleaned)
        except ValueError:
            continue
        values.append(number)
        if is_percent:
            values.append(number / 100)
    return values


def _number_matches(found: float, expected: float, tolerance: float) -> bool:
    if expected == 0:
        return abs(found) <= tolerance
    return abs(found - expected) / max(abs(expected), 1e-9) <= tolerance


def _value_matches(value: Any, text: str, tolerance: float = 0.02) -> bool:
    if isinstance(value, bool):
        return _text(value) in text
    if isinstance(value, (int, float, Decimal)):
        expected = float(value)
        return any(_number_matches(found, expected, tolerance) for found in _numbers(text))
    return _text(value) in text if value is not None else True


class FactChecker:
    """Execute gold fact SQL and check whether the transcript contains it."""

    def __init__(self, executor: ReadOnlyExecutor) -> None:
        self.executor = executor

    def check(self, fact: BusinessFact, transcript: str) -> FactCheckResult:
        lowered = _text(transcript)
        terms_ok = all(_text(term) in lowered for term in fact.must_include)
        try:
            result = self.executor.execute(fact.sql)
            rows = [[_plain(value) for value in row] for row in result.rows]
        except Exception as exc:  # noqa: BLE001 - a bad fact is reported, not hidden
            return FactCheckResult(
                key=fact.key,
                description=fact.description,
                required=fact.required,
                expected=[],
                note=f"fact SQL failed: {exc}",
            )

        if not rows:
            return FactCheckResult(
                key=fact.key,
                description=fact.description,
                required=fact.required,
                expected=[],
                coverage=1.0 if terms_ok else 0.0,
                note="fact returned no rows",
            )

        if len(rows) > 1:
            coverage = 1.0 if terms_ok else 0.0
            return FactCheckResult(
                key=fact.key,
                description=fact.description,
                required=fact.required,
                matched=coverage >= 1.0,
                coverage=coverage,
                expected=rows[:10],
                note="multi-row fact checked via must_include terms",
            )

        row = rows[0]
        label_ok = True
        value_ok = True
        if len(row) >= 2:
            label_ok = _text(row[0]) in lowered
            value_ok = _value_matches(row[1], transcript, fact.tolerance)
        elif len(row) == 1:
            value_ok = _value_matches(row[0], transcript, fact.tolerance)

        matched = terms_ok and label_ok and value_ok
        coverage = 1.0 if matched else (0.5 if value_ok or label_ok or terms_ok else 0.0)
        return FactCheckResult(
            key=fact.key,
            description=fact.description,
            required=fact.required,
            matched=matched,
            coverage=coverage,
            expected=rows,
            note="" if matched else "fact not found in transcript",
        )
