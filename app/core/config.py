"""Application configuration loaded from environment / .env.

Paths are resolved against the repository root instead of the current working
directory so that commands behave the same from any shell (Windows included).
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ENV_FILE = PROJECT_ROOT / ".env"

_PATH_FIELDS = (
    "duckdb_path",
    "semantic_dir",
    "eval_suite_dir",
    "chroma_path",
    "embedding_cache_path",
)


class Settings(BaseSettings):
    """Runtime settings. Secrets must come from env, never from git."""

    model_config = SettingsConfigDict(
        env_file=str(DEFAULT_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "insightflow"
    app_version: str = "0.1.0"
    app_env: str = "dev"
    log_level: str = "INFO"

    database_url: str = "postgresql+asyncpg://insightflow:insightflow@localhost:5432/insightflow"
    redis_url: str = "redis://localhost:6379/0"

    duckdb_path: Path = PROJECT_ROOT / "data" / "warehouse.duckdb"
    semantic_dir: Path = PROJECT_ROOT / "app" / "semantic"
    eval_suite_dir: Path = PROJECT_ROOT / "app" / "evals" / "suites"
    chroma_path: Path = PROJECT_ROOT / "data" / "chroma"
    embedding_cache_path: Path = PROJECT_ROOT / "data" / "fastembed_cache"

    vector_backend: Literal["none", "chroma"] = "none"
    embedding_backend: Literal["none", "fastembed", "hashing"] = "none"
    embedding_model: str = "BAAI/bge-small-zh-v1.5"
    chroma_collection: str = "semantic_docs"
    vector_top_k: int = Field(default=20, ge=1, le=100)
    hybrid_rrf_k: int = Field(default=60, ge=1, le=200)

    llm_api_key: str = Field(default="", repr=False)
    llm_base_url: str = "https://api.deepseek.com"
    llm_model: str = "deepseek-flash"
    llm_thinking: bool = False
    llm_temperature: float = 0.0
    llm_timeout_seconds: float = Field(default=60.0, ge=1.0)
    llm_max_tokens: int = Field(default=2000, ge=64)

    jwt_secret: str = Field(default="change-me", repr=False)
    jwt_expire_minutes: int = 60
    demo_password: str = Field(default="", repr=False)

    query_max_rows: int = Field(default=1000, ge=1, le=100_000)
    query_timeout_ms: int = Field(default=30_000, ge=100)
    context_token_budget: int = Field(default=32_000, ge=1000)
    agent_max_sql_attempts: int = Field(default=2, ge=1, le=5)
    agent_max_steps: int = Field(default=12, ge=4, le=50)
    # auto routes lookups to the single agent and analysis to multi-agent.
    # single/multi force one pipeline for comparison and debugging.
    agent_mode: Literal["auto", "single", "multi"] = "auto"
    multi_agent_max_subqueries: int = Field(default=4, ge=1, le=6)
    multi_agent_max_followups: int = Field(default=2, ge=0, le=4)
    multi_agent_max_parallel: int = Field(default=3, ge=1, le=4)
    multi_agent_plan_templates: bool = True

    chat_rate_limit: int = Field(default=10, ge=1)
    eval_rate_limit: int = Field(default=2, ge=1)
    query_rate_limit: int = Field(default=5, ge=1)
    rate_limit_window_seconds: int = Field(default=60, ge=1)

    @field_validator(*_PATH_FIELDS, mode="after")
    @classmethod
    def _resolve_project_path(cls, value: Path) -> Path:
        return value if value.is_absolute() else (PROJECT_ROOT / value).resolve()

    @model_validator(mode="after")
    def _production_security(self) -> Settings:
        if self.app_env == "production":
            if len(self.jwt_secret) < 32 or self.jwt_secret == "change-me":
                raise ValueError("production requires a strong JWT_SECRET (>=32 chars)")
            if not self.llm_api_key:
                raise ValueError("production requires LLM_API_KEY")
        return self

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def vector_enabled(self) -> bool:
        return self.vector_backend != "none" and self.embedding_backend != "none"

    def as_safe_dict(self) -> dict[str, Any]:
        """Configuration snapshot without secrets (for logs/diagnostics)."""
        data = self.model_dump()
        data["jwt_secret"] = "***"
        data["llm_api_key"] = "***" if self.llm_api_key else ""
        data["demo_password"] = "***" if self.demo_password else ""
        data["database_url"] = _redact_url_password(self.database_url)
        return data


def _redact_url_password(url: str) -> str:
    if "@" not in url:
        return url
    scheme, rest = url.split("://", 1) if "://" in url else ("", url)
    credentials, host = rest.rsplit("@", 1)
    if ":" in credentials:
        user = credentials.split(":", 1)[0]
        return f"{scheme}://{user}:***@{host}"
    return url


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings instance."""
    return Settings()


def reload_settings() -> Settings:
    """Clear the cache and reload settings (used by tests/admin reload)."""
    get_settings.cache_clear()
    return get_settings()
