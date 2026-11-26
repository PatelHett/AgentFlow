from __future__ import annotations

from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class OpenAISettings(BaseSettings):
    """Read from AGENTFLOW_* environment variables or a local .env. The key is a SecretStr so it
    never appears in reprs, logs or error messages."""

    model_config = SettingsConfigDict(env_prefix="AGENTFLOW_", env_file=".env", extra="ignore")

    openai_api_key: SecretStr | None = None
    openai_base_url: str | None = None
    llm_model: str = "gpt-4o-mini"
    llm_timeout_seconds: float = 30.0
    llm_max_retries: int = 2
    llm_retry_base_delay_seconds: float = 0.5
    # Environment default provider (ADR-023); an organization default or an Agent overrides it.
    llm_provider: Literal["openai", "ollama", "mock"] = "openai"
    ollama_base_url: str = "http://ollama:11434"  # reachable only on the compose network
    ollama_model: str = "llama3.1:8b"
    ollama_timeout_seconds: float = 120.0
