"""Load and persist evaluation suite JSON files."""

from __future__ import annotations

import json
from pathlib import Path

from app.core.errors import EvalError
from app.evals.models import EvalSuiteSpec


def load_suite(path: Path | str) -> EvalSuiteSpec:
    """Load and validate a suite JSON file."""
    suite_path = Path(path)
    if not suite_path.exists():
        raise EvalError(f"eval suite not found: {suite_path}")
    try:
        payload = json.loads(suite_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise EvalError(f"invalid eval suite JSON in {suite_path.name}: {exc}") from exc
    try:
        return EvalSuiteSpec.model_validate(payload)
    except Exception as exc:  # pydantic ValidationError
        raise EvalError(f"invalid eval suite {suite_path.name}: {exc}") from exc


def save_suite(path: Path | str, suite: EvalSuiteSpec) -> None:
    """Write a suite back as stable, readable JSON."""
    suite_path = Path(path)
    suite_path.parent.mkdir(parents=True, exist_ok=True)
    payload = suite.model_dump(mode="json", exclude_none=True)
    suite_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
