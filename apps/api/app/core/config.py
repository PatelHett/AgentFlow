import os
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from agentflow_execution.hardening import (
    weak_database_url_reason,
    weak_secret_reason,
)


class Settings(BaseSettings):
    """Runtime configuration, read from AGENTFLOW_* environment variables or a local .env."""

    # hide_input_in_errors: a startup refusal must never echo a rejected secret (ADR-018).
    model_config = SettingsConfigDict(
        env_prefix="AGENTFLOW_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )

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
    # "dev" accepts any email without a password (refused in production). "local" checks a
    # password against operator-provisioned hashes (``local_users``, see docs/architecture/auth.md).
    auth_provider: Literal["dev", "local"] = "dev"
    local_users: SecretStr | None = None
    access_token_ttl_seconds: int = Field(default=900, gt=0)
    session_ttl_seconds: int = Field(default=30 * 24 * 3600, gt=0)
    invitation_ttl_seconds: int = Field(default=7 * 24 * 3600, gt=0)

    # External integrations (ADR-013). Secrets: never logged, never returned by the API.
    # "key_id:fernet_key" pairs, comma separated: the first encrypts, the others decrypt old rows.
    encryption_keys: SecretStr | None = None
    google_client_id: str = ""
    google_client_secret: SecretStr | None = None
    google_redirect_uri: str = "http://localhost:3000/api/integrations/gmail/callback"
    oauth_state_ttl_seconds: int = Field(default=600, gt=0)
    # Durable execution (ADR-011): the API is only a Temporal client.
    temporal_address: str = "localhost:7233"
    temporal_namespace: str = "default"
    task_queue: str = "agentflow-executions"
    execution_timeout_seconds: int = Field(default=24 * 3600, gt=0)  # whole-execution budget
    # Scheduled runs (ADR-015): a fire that the worker picks up this long after its scheduled
    # instant counts as late (worker down or backlogged) and the schedule's missed-run policy
    # decides. Sized for ordinary queueing delay; AGENTFLOW_SCHEDULE_LATE_GRACE_SECONDS.
    schedule_late_grace_seconds: int = Field(default=300, ge=0)
    # Real-time updates (ADR-016). EventSource cannot send an Authorization header, so a client
    # first trades its access token for a stream token that is valid for a few seconds.
    stream_token_ttl_seconds: int = Field(default=60, gt=0)
    stream_poll_interval_seconds: float = Field(default=0.5, gt=0)
    stream_max_seconds: int = Field(default=900, gt=0)  # then the stream ends; clients reconnect
    # Concurrent open streams (each polls the database); a clear 429 beyond these.
    stream_max_per_user: int = Field(default=5, gt=0)
    stream_max_per_org: int = Field(default=50, gt=0)

    # Billing (ADR-017). The webhook secret has no default: while it is empty, the webhook
    # endpoint refuses every request (503) instead of accepting unsigned ones.
    billing_provider: Literal["mock"] = "mock"
    billing_webhook_secret: SecretStr | None = None
    billing_webhook_tolerance_seconds: int = Field(default=300, gt=0)

    # Webhook triggers (ADR-028): the externally reachable base URL of this API, used to build the
    # webhook URLs shown to admins (behind the proxy this is its public https address).
    public_base_url: str = "http://localhost:8000"

    # HTTP hardening (ADR-018). Empty allow-list = no cross-origin access (the browser only talks
    # to the web app, which calls this API server-side).
    cors_allowed_origins: str = ""
    hsts_enabled: bool = False  # only behind TLS (the reverse proxy in docker-compose.prod.yml)
    max_request_bytes: int = Field(default=1_048_576, gt=0)
    # Behind the reverse proxy the client address is the proxy's: trust its X-Forwarded-For.
    trust_forwarded_for: bool = False

    # Rate limits (ADR-018): requests per window and client address. None = on in production only.
    rate_limit_enabled: bool | None = None
    rate_limit_window_seconds: int = Field(default=60, gt=0)
    rate_limit_login: int = Field(default=10, gt=0)
    rate_limit_login_per_account: int = Field(default=10, gt=0)
    rate_limit_refresh: int = Field(default=30, gt=0)
    rate_limit_webhook: int = Field(default=120, gt=0)
    rate_limit_hooks: int = Field(default=600, gt=0)  # ADR-028: per source, before authentication
    rate_limit_oauth_callback: int = Field(default=30, gt=0)
    rate_limit_generation: int = Field(default=10, gt=0)
    rate_limit_execution_start: int = Field(default=30, gt=0)

    # Structured JSON logs (ADR-018). None = on in production only.
    log_json: bool | None = None

    @property
    def json_logs_active(self) -> bool:
        return self.environment == "production" if self.log_json is None else self.log_json

    def known_secrets(self) -> list[str]:
        """Exact secret values the log formatter masks wherever they might appear."""
        values: list[str | None] = [
            self.auth_signing_key.get_secret_value() if self.auth_signing_key else None,
            self.billing_webhook_secret.get_secret_value() if self.billing_webhook_secret else None,
            self.google_client_secret.get_secret_value() if self.google_client_secret else None,
            self.encryption_keys.get_secret_value() if self.encryption_keys else None,
            self.local_users.get_secret_value() if self.local_users else None,
            urlsplit(self.database_url).password if self.database_url else None,
        ]
        return [v for v in values if v]

    @property
    def rate_limits_active(self) -> bool:
        if self.rate_limit_enabled is None:
            return self.environment == "production"
        return self.rate_limit_enabled

    def rate_limit_for(self, bucket: str) -> int:
        limit = getattr(self, f"rate_limit_{bucket}", None)
        if not isinstance(limit, int):
            raise KeyError(f"unknown rate limit bucket {bucket!r}")
        return limit

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_allowed_origins.split(",") if origin.strip()]

    @model_validator(mode="after")
    def _refuse_unsafe_production(self) -> "Settings":
        """Production never starts with missing or weak secrets or development defaults."""
        if self.environment != "production":
            return self
        problems: list[str] = []

        def check(name: str, reason: str | None) -> None:
            if reason is not None:
                problems.append(f"AGENTFLOW_{name} {reason}")

        signing = self.auth_signing_key.get_secret_value() if self.auth_signing_key else None
        check("AUTH_SIGNING_KEY", weak_secret_reason(signing))
        check("DATABASE_URL", weak_database_url_reason(self.database_url))
        if self.auth_provider == "dev":
            problems.append("AGENTFLOW_AUTH_PROVIDER=dev is not allowed in production")
        if self.auth_provider == "local" and not (
            self.local_users and self.local_users.get_secret_value().strip()
        ):
            problems.append("AGENTFLOW_LOCAL_USERS is empty: nobody could log in")
        if self.billing_webhook_secret and self.billing_webhook_secret.get_secret_value():
            check(
                "BILLING_WEBHOOK_SECRET",
                weak_secret_reason(self.billing_webhook_secret.get_secret_value()),
            )
        if "*" in self.cors_origins:
            problems.append("AGENTFLOW_CORS_ALLOWED_ORIGINS must not contain '*' in production")
        if problems:
            raise ValueError("unsafe production configuration: " + "; ".join(problems))
        return self


def load_settings() -> Settings:
    """Settings from the environment, a local .env and, if set, the secrets directory.

    ``AGENTFLOW_SECRETS_DIR`` (Docker secrets mount at /run/secrets) holds one file per secret
    named like the variable in lower case (``agentflow_auth_signing_key``). Precedence is
    pydantic-settings' usual one: init > environment > .env > secret files.
    """
    secrets_dir = os.environ.get("AGENTFLOW_SECRETS_DIR")
    return Settings(_secrets_dir=secrets_dir) if secrets_dir else Settings()
