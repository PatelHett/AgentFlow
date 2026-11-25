from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration, read from AGENTFLOW_* environment variables or a local .env."""

    model_config = SettingsConfigDict(env_prefix="AGENTFLOW_", env_file=".env", extra="ignore")

    environment: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    service_name: str = "agentflow-api"
    service_version: str = "0.1.0"
    database_url: str | None = None

    # Authentication (ADR-004). The signing key has no default and must come from the environment.
    auth_signing_key: SecretStr | None = None
    auth_provider: Literal["dev"] = "dev"
    access_token_ttl_seconds: int = Field(default=900, gt=0)
    session_ttl_seconds: int = Field(default=30 * 24 * 3600, gt=0)
    invitation_ttl_seconds: int = Field(default=7 * 24 * 3600, gt=0)

    # Durable execution (ADR-011): the API is only a Temporal client.
    temporal_address: str = "localhost:7233"
    temporal_namespace: str = "default"
    task_queue: str = "agentflow-executions"
    execution_timeout_seconds: int = Field(default=24 * 3600, gt=0)  # whole-execution budget
