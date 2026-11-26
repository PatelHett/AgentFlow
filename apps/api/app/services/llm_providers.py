"""Organization-level LLM provider settings (ADR-023 owner extension).

Security properties enforced here:
- The API key is write-only. It is encrypted with the ADR-013 cipher (key id stored beside the
  ciphertext) and decrypted only in memory to build a provider; no response, audit entry, log or
  error message contains it.
- Storing a key without a usable ``AGENTFLOW_ENCRYPTION_KEYS`` is refused with a clear error.
- Only Admins and Owners write; every member may list (without secrets).
"""

import logging
import time
import uuid
from collections.abc import Sequence
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agentflow_integrations import CredentialCipher, CredentialError, SealedCredentials
from agentflow_llm import (
    LLMError,
    LLMRequest,
    Message,
    OpenAISettings,
    ProviderSpec,
    ProviderType,
    build_provider,
)
from app.models import LLMProviderConfig
from app.models.enums import LLMProviderType
from app.repositories.scoped import AuditLogRepository, LLMProviderConfigRepository, OrgScope
from app.schemas.llm_providers import (
    LLMProviderCreate,
    LLMProviderResponse,
    LLMProviderUpdate,
    ProviderPreset,
    ProviderTestResult,
)
from app.services.authorization import Permission, require
from app.services.errors import (
    ConflictError,
    EncryptionNotConfiguredError,
    NotFoundError,
    UnprocessableError,
)

logger = logging.getLogger(__name__)

KEYED_TYPES = {LLMProviderType.OPENAI_COMPATIBLE, LLMProviderType.OPENAI}

PRESETS: tuple[ProviderPreset, ...] = (
    ProviderPreset(
        id="groq",
        label="Groq",
        type="openai_compatible",
        base_url="https://api.groq.com/openai/v1",
        default_model="llama-3.3-70b-versatile",
        needs_key=True,
        note="Free tier with rate limits. Create a key in the Groq console.",
    ),
    ProviderPreset(
        id="openrouter",
        label="OpenRouter",
        type="openai_compatible",
        base_url="https://openrouter.ai/api/v1",
        default_model="meta-llama/llama-3.3-70b-instruct:free",
        needs_key=True,
        note="Models ending in :free cost nothing. Edit the model name freely.",
    ),
    ProviderPreset(
        id="openai",
        label="OpenAI",
        type="openai",
        base_url=None,
        default_model="gpt-4o-mini",
        needs_key=True,
    ),
    ProviderPreset(
        id="ollama",
        label="Ollama (local)",
        type="ollama",
        base_url="http://ollama:11434",
        default_model="llama3.1:8b",
        needs_key=False,
        note="Needs the local-llm compose profile and a manually pulled model.",
    ),
)


def to_response(row: LLMProviderConfig) -> LLMProviderResponse:
    return LLMProviderResponse(
        id=row.id,
        name=row.name,
        type=row.type,
        base_url=row.base_url,
        default_model=row.default_model,
        has_key=row.encrypted_api_key is not None,
        is_default=row.is_default,
        enabled=row.enabled,
        created_by_id=row.created_by_id,
        updated_by_id=row.updated_by_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _validate_url(url: str | None) -> None:
    if url is None:
        return
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise UnprocessableError("base_url must be an http:// or https:// URL")
    if parts.username or parts.password:
        raise UnprocessableError("base_url must not contain credentials; use the key field")


def _spec(row: LLMProviderConfig, cipher: CredentialCipher | None) -> ProviderSpec:
    """The provider spec for a stored row, with its key decrypted in memory only."""
    api_key: SecretStr | None = None
    if row.encrypted_api_key is not None and row.encryption_key_id is not None:
        if cipher is None:
            raise CredentialError("no encryption key configured")
        api_key = SecretStr(
            cipher.decrypt_text(SealedCredentials(row.encrypted_api_key, row.encryption_key_id))
        )
    return ProviderSpec(
        type=ProviderType(row.type),
        name=row.name,
        base_url=row.base_url,
        default_model=row.default_model,
        api_key=api_key,
        is_default=row.is_default,
    )


class DatabaseOrganizationProviderSource:
    """The resolver's organization layer (ADR-023): enabled providers of the scope's organization
    with their keys decrypted. A row whose key cannot be decrypted is skipped (logged without any
    secret) so one broken row cannot take every provider down."""

    def __init__(self, session: Session, scope: OrgScope, cipher: CredentialCipher | None) -> None:
        self._scope = scope
        self._cipher = cipher
        self._repo = LLMProviderConfigRepository(session, scope)

    def enabled_providers(self, organization_id: uuid.UUID) -> Sequence[ProviderSpec]:
        if organization_id != self._scope.organization_id:
            return []
        specs: list[ProviderSpec] = []
        for row in self._repo.enabled():
            try:
                specs.append(_spec(row, self._cipher))
            except CredentialError:
                logger.warning("LLM provider %s skipped: its key cannot be decrypted", row.id)
        return specs


class LLMProviderService:
    def __init__(
        self,
        session: Session,
        scope: OrgScope,
        cipher: CredentialCipher | None,
        *,
        environment: str | None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._db = session
        self._scope = scope
        self._cipher = cipher
        self._environment = environment
        self._http = http_client
        self._repo = LLMProviderConfigRepository(session, scope)
        self._audit = AuditLogRepository(session, scope)

    # -- reads (any member) -----------------------------------------------------------------

    def presets(self) -> list[ProviderPreset]:
        require(self._scope, Permission.LLM_PROVIDERS_READ)
        return list(PRESETS)

    def list(self) -> list[LLMProviderResponse]:
        require(self._scope, Permission.LLM_PROVIDERS_READ)
        return [to_response(row) for row in self._repo.list()]

    def get(self, provider_id: uuid.UUID) -> LLMProviderResponse:
        require(self._scope, Permission.LLM_PROVIDERS_READ)
        return to_response(self._row(provider_id))

    # -- writes (Admin / Owner) -------------------------------------------------------------

    def create(self, body: LLMProviderCreate) -> LLMProviderResponse:
        require(self._scope, Permission.LLM_PROVIDERS_MANAGE)
        self._validate(LLMProviderType(body.type), body.base_url, body.default_model)
        if body.enabled is False and body.is_default:
            raise UnprocessableError("a disabled provider cannot be the default")
        if self._repo.find_by_name(body.name) is not None:
            raise ConflictError("a provider with this name already exists")
        sealed = self._seal(LLMProviderType(body.type), body.api_key)
        if body.is_default:
            self._repo.unset_default()
        try:
            row = self._repo.add(
                name=body.name,
                type=body.type,
                base_url=body.base_url,
                default_model=body.default_model,
                encrypted_api_key=sealed.ciphertext if sealed else None,
                encryption_key_id=sealed.key_id if sealed else None,
                is_default=body.is_default,
                enabled=body.enabled,
                created_by_id=self._scope.user_id,
            )
        except IntegrityError:
            self._db.rollback()
            raise ConflictError("a provider with this name already exists") from None
        self._audit.record(
            "llm_provider.create",
            "llm_provider",
            resource_id=row.id,
            details={
                "name": row.name,
                "type": row.type,
                "base_url": row.base_url,
                "default_model": row.default_model,
                "is_default": row.is_default,
                "enabled": row.enabled,
                "api_key_changed": sealed is not None,
            },
        )
        self._db.commit()
        return to_response(row)

    def update(self, provider_id: uuid.UUID, body: LLMProviderUpdate) -> LLMProviderResponse:
        require(self._scope, Permission.LLM_PROVIDERS_MANAGE)
        row = self._row(provider_id)
        fields = body.model_fields_set
        provider_type = LLMProviderType(row.type)
        base_url = body.base_url if "base_url" in fields else row.base_url
        model = body.default_model if "default_model" in fields else row.default_model
        self._validate(provider_type, base_url, model)
        changes: dict[str, object] = {}
        for name in ("name", "enabled"):
            if name in fields and getattr(body, name) is not None:
                changes[name] = getattr(body, name)
        for name in ("base_url", "default_model"):
            if name in fields:  # an explicit null clears the value
                changes[name] = getattr(body, name)
        if (
            "name" in changes
            and changes["name"] != row.name
            and self._repo.find_by_name(str(changes["name"])) is not None
        ):
            raise ConflictError("a provider with this name already exists")
        key_changed = False
        if body.api_key is not None:
            sealed = self._seal(provider_type, body.api_key)
            if sealed is not None:
                changes["encrypted_api_key"] = sealed.ciphertext
                changes["encryption_key_id"] = sealed.key_id
                key_changed = True
        elif body.clear_api_key:
            changes["encrypted_api_key"] = None
            changes["encryption_key_id"] = None
            key_changed = True
        enabled_after = changes.get("enabled", row.enabled)
        default_after = body.is_default if body.is_default is not None else row.is_default
        if default_after and not enabled_after:
            if body.is_default:
                raise UnprocessableError("a disabled provider cannot be the default")
            default_after = False  # disabling the default provider clears the default
        if default_after:
            self._repo.unset_default(except_id=row.id)
        changes["is_default"] = default_after
        changes["updated_by_id"] = self._scope.user_id
        updated = self._repo.update(row.id, **changes)
        if updated is None:  # deleted concurrently
            raise NotFoundError("llm provider")
        self._audit.record(
            "llm_provider.update",
            "llm_provider",
            resource_id=row.id,
            details={
                "name": updated.name,
                "changed": sorted(
                    k
                    for k in changes
                    if k not in {"encrypted_api_key", "encryption_key_id", "updated_by_id"}
                ),
                "api_key_changed": key_changed,
            },
        )
        self._db.commit()
        return to_response(updated)

    def delete(self, provider_id: uuid.UUID) -> None:
        require(self._scope, Permission.LLM_PROVIDERS_MANAGE)
        row = self._row(provider_id)
        details = {"name": row.name, "type": row.type}
        self._repo.delete(row.id)
        self._audit.record(
            "llm_provider.delete", "llm_provider", resource_id=provider_id, details=details
        )
        self._db.commit()

    async def test_connection(self, provider_id: uuid.UUID) -> ProviderTestResult:
        """One tiny completion. Failures are reported, never raised, and never echo the key."""
        require(self._scope, Permission.LLM_PROVIDERS_MANAGE)
        row = self._row(provider_id)
        try:
            spec = _spec(row, self._cipher)
        except CredentialError:
            return ProviderTestResult(
                ok=False, error="The stored key cannot be decrypted; enter the key again."
            )
        secret = spec.api_key.get_secret_value() if spec.api_key else None
        started = time.monotonic()
        try:
            provider = build_provider(
                spec,
                env=OpenAISettings(_env_file=None, llm_max_retries=0, llm_timeout_seconds=15.0),
                http_client=self._http,
            )
            response = await provider.complete(
                LLMRequest(
                    messages=[Message(role="user", content="Reply with the single word OK.")],
                    max_tokens=8,
                    temperature=0,
                )
            )
        except LLMError as exc:
            return ProviderTestResult(ok=False, error=_scrub(str(exc), secret))
        except Exception as exc:  # noqa: BLE001 - a test must report, never raise
            return ProviderTestResult(ok=False, error=f"Unexpected error ({type(exc).__name__})")
        return ProviderTestResult(
            ok=True,
            model=response.model,
            latency_ms=int((time.monotonic() - started) * 1000),
        )

    # -- helpers ----------------------------------------------------------------------------

    def _row(self, provider_id: uuid.UUID) -> LLMProviderConfig:
        row = self._repo.get(provider_id)  # a foreign organization's row is simply absent
        if row is None:
            raise NotFoundError("llm provider")
        return row

    def _validate(
        self, provider_type: LLMProviderType, base_url: str | None, model: str | None
    ) -> None:
        _validate_url(base_url)
        if provider_type is LLMProviderType.OPENAI_COMPATIBLE and not (base_url and model):
            raise UnprocessableError("an OpenAI-compatible provider needs a base URL and a model")
        if provider_type is LLMProviderType.MOCK and self._environment == "production":
            raise UnprocessableError("the mock provider is not available in production")

    def _seal(
        self, provider_type: LLMProviderType, api_key: SecretStr | None
    ) -> SealedCredentials | None:
        if api_key is None:
            return None
        if provider_type not in KEYED_TYPES:
            raise UnprocessableError("this provider type does not take an API key")
        value = api_key.get_secret_value().strip()
        if not value or len(value) > 500:
            raise UnprocessableError("the API key must be between 1 and 500 characters")
        if self._cipher is None:
            raise EncryptionNotConfiguredError("AGENTFLOW_ENCRYPTION_KEYS")
        return self._cipher.encrypt_text(value)


def _scrub(message: str, secret: str | None) -> str:
    return message.replace(secret, "***") if secret else message
