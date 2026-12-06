"""Prometheus endpoint and production config guard."""

from __future__ import annotations

import httpx
import pytest
from pydantic import ValidationError

from app.core.config import Settings


async def test_internal_metrics_endpoint(api_client: httpx.AsyncClient) -> None:
    response = await api_client.get("/internal/metrics")
    assert response.status_code == 200
    assert "insightflow_agent_runs_total" in response.text
    assert "insightflow_http_requests_total" in response.text


def test_production_rejects_default_jwt() -> None:
    with pytest.raises(ValidationError):
        Settings(
            app_env="production",
            jwt_secret="change-me",
            llm_api_key="test-key",
        )


def test_production_requires_llm_key() -> None:
    with pytest.raises(ValidationError):
        Settings(
            app_env="production",
            jwt_secret="x" * 40,
            llm_api_key="",
        )


def test_production_accepts_strong_config() -> None:
    settings = Settings(
        app_env="production",
        jwt_secret="x" * 40,
        llm_api_key="test-key",
    )
    assert settings.app_env == "production"
