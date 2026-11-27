"""LLM adapters (OpenAI-compatible, fake) behind one contract."""

from app.llm.factory import build_llm_client
from app.llm.models import LlmClient, LlmMessage, LlmResponse, LlmUsage

__all__ = [
    "LlmClient",
    "LlmMessage",
    "LlmResponse",
    "LlmUsage",
    "build_llm_client",
]
