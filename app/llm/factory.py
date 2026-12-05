"""Select the LLM implementation from settings."""

from __future__ import annotations

from app.core.config import Settings
from app.llm.fake import DisabledLlmClient
from app.llm.models import LlmClient
from app.llm.openai_compatible import OpenAICompatibleClient


def build_llm_client(settings: Settings) -> LlmClient:
    """Return a DeepSeek/OpenAI-compatible client, or a fail-closed stub."""
    if not settings.llm_api_key:
        return DisabledLlmClient()
    return OpenAICompatibleClient(
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        temperature=settings.llm_temperature,
        timeout_seconds=settings.llm_timeout_seconds,
        max_tokens=settings.llm_max_tokens,
        thinking=settings.llm_thinking,
    )
