"""Trusted startup code: builds the tool runner the worker's ``action.tool`` nodes use (ADR-012).

This is the only place tools are registered for the worker; workflows and users cannot add any.
"""

from collections.abc import Callable

import httpx
from sqlalchemy import Engine

from agentflow_integrations import CredentialCipher, GmailConnector, GoogleClientConfig
from agentflow_integrations.connector import Connector
from agentflow_llm import LLMProvider
from agentflow_tools import BuiltinDependencies, ToolRunner, default_tool_registry
from agentflow_tools.netguard import HttpPolicy
from worker.config import WorkerSettings
from worker.tool_adapters import (
    PostgresApprovalVerifier,
    PostgresAuditSink,
    PostgresConnectionResolver,
    PostgresIdempotencyStore,
    PostgresToolPermissions,
)


def build_tool_runner(
    engine: Engine, settings: WorkerSettings, provider_factory: Callable[[], LLMProvider]
) -> ToolRunner:
    hosts = frozenset(
        h.strip().lower() for h in settings.http_allowed_hosts.split(",") if h.strip()
    )
    registry = default_tool_registry(
        BuiltinDependencies(
            llm_provider=provider_factory, http_policy=HttpPolicy(allowed_hosts=hosts)
        )
    )
    # Compose passes empty strings for unset values: empty means "not configured".
    keys = settings.encryption_keys.get_secret_value().strip() if settings.encryption_keys else ""
    cipher = CredentialCipher.from_setting(keys) if keys else None
    google_secret = (
        settings.google_client_secret.get_secret_value()
        if settings.google_client_secret is not None
        else ""
    )
    connectors: dict[str, Connector] = {}
    if settings.google_client_id and google_secret:
        config = GoogleClientConfig(
            client_id=settings.google_client_id,
            client_secret=google_secret,
            redirect_uri=settings.google_redirect_uri,
        )
        connectors["gmail"] = GmailConnector(
            config, httpx.Client(timeout=httpx.Timeout(10.0), follow_redirects=False)
        )
    return ToolRunner(
        registry,
        PostgresToolPermissions(engine),
        PostgresAuditSink(engine),
        idempotency=PostgresIdempotencyStore(engine),
        connections=PostgresConnectionResolver(engine, cipher, connectors),
        approvals=PostgresApprovalVerifier(engine),
    )
