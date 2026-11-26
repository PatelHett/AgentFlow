from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration, read from AGENTFLOW_* environment variables or a local .env."""

    model_config = SettingsConfigDict(env_prefix="AGENTFLOW_", env_file=".env", extra="ignore")

    # No default on purpose: a deployment that forgets AGENTFLOW_ENVIRONMENT must not be mistaken
    # for development. The dev auth provider refuses to start unless this is development or test.
    environment: Literal["development", "test", "production"] | None = None
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    service_name: str = "agentflow-api"
    service_version: str = "0.1.0"
    database_url: str | None = None

    @field_validator("environment", mode="before")
    @classmethod
    def _empty_environment_is_unset(cls, value: object) -> object:
        # docker compose passes `${AGENTFLOW_ENVIRONMENT:-}` as "" when the variable is not set.
        return None if value == "" else value

    # Authentication (ADR-004). The signing key has no default and must come from the environment.
    auth_signing_key: SecretStr | None = None
    auth_provider: Literal["dev"] = "dev"
    access_token_ttl_seconds: int = Field(default=900, gt=0)
    session_ttl_seconds: int = Field(default=30 * 24 * 3600, gt=0)
    invitation_ttl_seconds: int = Field(default=7 * 24 * 3600, gt=0)

    # External integrations (ADR-013). Secrets: never logged, never returned by the API.
    # "key_id:fernet_key" pairs, comma separated: the first encrypts, the others decrypt old rows.
    encryption_keys: SecretStr | None = None
    google_client_id: str = ""
    google_client_secret: SecretStr | None = None
    google_redirect_uri: str = "http://localhost:8000/integrations/gmail/callback"
    oauth_state_ttl_seconds: int = Field(default=600, gt=0)
    # Durable execution (ADR-011): the API is only a Temporal client.
    temporal_address: str = "localhost:7233"
    temporal_namespace: str = "default"
    task_queue: str = "agentflow-executions"
    execution_timeout_seconds: int = Field(default=24 * 3600, gt=0)  # whole-execution budget
    # Real-time updates (ADR-016). EventSource cannot send an Authorization header, so a client
    # first trades its access token for a stream token that is valid for a few seconds.
    stream_token_ttl_seconds: int = Field(default=60, gt=0)
    stream_poll_interval_seconds: float = Field(default=0.5, gt=0)
    stream_max_seconds: int = Field(default=900, gt=0)  # then the stream ends; clients reconnect

    # Billing (ADR-017). The webhook secret has no default: while it is empty, the webhook
    # endpoint refuses every request (503) instead of accepting unsigned ones.
    billing_provider: Literal["mock"] = "mock"
    billing_webhook_secret: SecretStr | None = None
    billing_webhook_tolerance_seconds: int = Field(default=300, gt=0)
