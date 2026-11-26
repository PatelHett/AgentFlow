from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class WorkerSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AGENTFLOW_", env_file=".env", extra="ignore")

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
    # Human approvals (ADR-014): how long a person has to decide before the request expires.
    approval_ttl_seconds: int = 24 * 3600
    # Reconciliation of execution rows with Temporal (terminated / timed-out workflows).
    reconcile_interval_seconds: float = 300.0
    reconcile_grace_seconds: float = 600.0
