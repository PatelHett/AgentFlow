import os
from typing import Literal
from urllib.parse import urlsplit

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from agentflow_execution.hardening import weak_database_url_reason


class WorkerSettings(BaseSettings):
    # hide_input_in_errors: a startup refusal must never echo a rejected secret (ADR-018).
    model_config = SettingsConfigDict(
        env_prefix="AGENTFLOW_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )

    environment: Literal["development", "test", "production"] = "development"

    temporal_address: str = "localhost:7233"
    temporal_namespace: str = "default"
    task_queue: str = "agentflow-executions"
    database_url: str | None = None
    # Tools (ADR-012). Same names as the API's settings so one .env serves both.
    encryption_keys: SecretStr | None = None
    google_client_id: str = ""
    google_client_secret: SecretStr | None = None
    google_redirect_uri: str = "http://localhost:8000/integrations/gmail/callback"
    # Comma-separated hosts (exact, or "*.example.com") the http.request tool may call.
    # Empty = the tool can reach nothing.
    http_allowed_hosts: str = ""
    # Web search (ADR-021). The provider is trusted configuration: a Workflow never names one.
    search_provider: Literal["searxng", "mock"] = "searxng"
    searxng_url: str = "http://searxng:8080"  # compose service name, internal network only
    search_cache_enabled: bool = True
    search_cache_ttl_seconds: int = 600
    search_max_per_execution: int = 10
    # Shared state for the search cache and budget. Empty = per-process memory (single worker).
    redis_url: str = ""
    # Human approvals (ADR-014): how long a person has to decide before the request expires.
    approval_ttl_seconds: int = 24 * 3600
    # Reconciliation of execution rows with Temporal (terminated / timed-out workflows).
    reconcile_interval_seconds: float = 300.0
    reconcile_grace_seconds: float = 600.0

    # Structured JSON logs (ADR-018). None = on in production only.
    log_json: bool | None = None
    log_level: str = "INFO"

    @property
    def json_logs_active(self) -> bool:
        return self.environment == "production" if self.log_json is None else self.log_json

    def known_secrets(self) -> list[str]:
        """Exact secret values the log formatter masks wherever they might appear."""
        values: list[str | None] = [
            self.encryption_keys.get_secret_value() if self.encryption_keys else None,
            self.google_client_secret.get_secret_value() if self.google_client_secret else None,
            urlsplit(self.database_url).password if self.database_url else None,
        ]
        return [v for v in values if v]

    @model_validator(mode="after")
    def _refuse_unsafe_production(self) -> "WorkerSettings":
        if self.environment == "production":
            reason = weak_database_url_reason(self.database_url)
            if reason is not None:
                raise ValueError(
                    f"unsafe production configuration: AGENTFLOW_DATABASE_URL {reason}"
                )
        return self


def load_worker_settings() -> WorkerSettings:
    """Like the API: ``AGENTFLOW_SECRETS_DIR`` holds one file per secret (Docker secrets)."""
    secrets_dir = os.environ.get("AGENTFLOW_SECRETS_DIR")
    return WorkerSettings(_secrets_dir=secrets_dir) if secrets_dir else WorkerSettings()
