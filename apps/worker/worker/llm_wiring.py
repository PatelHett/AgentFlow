"""Trusted startup code: how the worker resolves LLM providers (ADR-023).

The organization layer reads ``llm_provider_configs`` and decrypts keys in memory with the ADR-013
cipher; the environment layer is ``AGENTFLOW_LLM_PROVIDER`` and friends. The worker never imports
the API, so the (small) query is repeated here.
"""

import logging
import uuid
from collections.abc import Sequence

from pydantic import SecretStr
from sqlalchemy import Engine, text

from agentflow_integrations import CredentialCipher, CredentialError, SealedCredentials
from agentflow_llm import (
    LayeredProviderResolver,
    LLMProvider,
    LLMProviderResolver,
    OpenAISettings,
    ProviderSpec,
    ProviderType,
)
from worker.config import WorkerSettings

logger = logging.getLogger(__name__)

_QUERY = text(
    "SELECT name, type, base_url, default_model, encrypted_api_key, encryption_key_id, is_default "
    "FROM llm_provider_configs WHERE organization_id = :org AND enabled ORDER BY name"
)


class PostgresOrganizationProviderSource:
    def __init__(self, engine: Engine, cipher: CredentialCipher | None) -> None:
        self._engine = engine
        self._cipher = cipher

    def enabled_providers(self, organization_id: uuid.UUID) -> Sequence[ProviderSpec]:
        with self._engine.connect() as conn:
            rows = conn.execute(_QUERY, {"org": organization_id}).all()
        specs: list[ProviderSpec] = []
        for name, kind, base_url, model, ciphertext, key_id, is_default in rows:
            api_key: SecretStr | None = None
            if ciphertext is not None:
                try:
                    if self._cipher is None:
                        raise CredentialError("no encryption key configured")
                    api_key = SecretStr(
                        self._cipher.decrypt_text(SealedCredentials(bytes(ciphertext), key_id))
                    )
                except CredentialError:
                    logger.warning("LLM provider %r skipped: its key cannot be decrypted", name)
                    continue
            specs.append(
                ProviderSpec(
                    type=ProviderType(kind),
                    name=name,
                    base_url=base_url,
                    default_model=model,
                    api_key=api_key,
                    is_default=is_default,
                )
            )
        return specs


class _NoOrganizationProviders:
    def enabled_providers(self, organization_id: uuid.UUID) -> Sequence[ProviderSpec]:
        return []


def environment_provider() -> LLMProvider:
    """The environment default (``AGENTFLOW_LLM_PROVIDER``): the factory used where no
    organization is known (tools that call a model)."""
    resolver = LayeredProviderResolver(_NoOrganizationProviders(), OpenAISettings())
    return resolver.resolve_llm_provider(uuid.UUID(int=0)).provider


def build_llm_resolver(engine: Engine, settings: WorkerSettings) -> LLMProviderResolver:
    keys = settings.encryption_keys.get_secret_value().strip() if settings.encryption_keys else ""
    cipher = CredentialCipher.from_setting(keys) if keys else None
    return LayeredProviderResolver(
        PostgresOrganizationProviderSource(engine, cipher), OpenAISettings()
    )
