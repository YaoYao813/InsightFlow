"""Guard against accidentally committing real secrets in .env.example."""

from __future__ import annotations

import re

from app.core.config import PROJECT_ROOT

SECRET_LIKE = re.compile(r"sk-[A-Za-z0-9_-]{20,}")


def test_env_example_has_no_real_secrets() -> None:
    text = (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8")
    assert not SECRET_LIKE.search(text), ".env.example must not contain a real API key"
    for line in text.splitlines():
        for prefix in ("LLM_API_KEY=", "DEMO_PASSWORD="):
            if line.startswith(prefix):
                assert line.split("=", 1)[1].strip() == "", (
                    f"{prefix} in .env.example must be empty; put secrets in .env"
                )
