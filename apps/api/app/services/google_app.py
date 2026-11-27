"""The organization's Google OAuth app (ADR-033).

An Owner or Admin configures one Google OAuth app (client id, client secret, public base URL) for
the whole organization. Every member then connects their own Gmail with it. Security properties:

- The client secret is write-only: encrypted with the ADR-013 cipher, decrypted only in memory to
  build a connector, and absent from every response, audit entry, log and error message.
- The redirect URI is derived from the public base URL, never typed, so what the Admin copies into
  Google Cloud Console is exactly what the server sends.
- Environment variables remain a fallback for a server that serves one organization.
"""

import logging
import uuid
from collections.abc import Mapping
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from agentflow_integrations import (
    CredentialCipher,
    CredentialError,
    GmailConnector,
    GoogleClientConfig,
    SealedCredentials,
)
from agentflow_integrations.connector import Connector
from app.models import OrganizationGoogleApp
from app.repositories.scoped import AuditLogRepository, OrganizationGoogleAppRepository, OrgScope
from app.schemas.integrations import GoogleAppSave, GoogleAppStatus
from app.services.authorization import Permission, require
from app.services.errors import (
    EncryptionNotConfiguredError,
    NotFoundError,
    UnprocessableError,
)

logger = logging.getLogger(__name__)

# The browser lands on the web app (the one public origin), whose route hands the callback to the
# API and then sends the person back to their connections page.
CALLBACK_PATH = "/api/integrations/gmail/callback"
_LOOPBACK = {"localhost", "127.0.0.1", "::1"}


def redirect_uri_for(public_base_url: str) -> str:
    return f"{public_base_url}{CALLBACK_PATH}"


def normalize_base_url(raw: str) -> str:
    """The web app origin without a trailing slash. Google allows http for loopback only."""
    url = raw.strip()
    parts = urlsplit(url)
    host = parts.hostname
    if parts.scheme not in {"http", "https"} or not host:
        raise UnprocessableError("public_base_url must be an http:// or https:// URL")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise UnprocessableError(
            "public_base_url must be a plain origin such as https://app.acme.com"
        )
    if parts.path not in {"", "/"}:
        raise UnprocessableError("public_base_url must not have a path")
    if parts.scheme == "http" and host not in _LOOPBACK:
        raise UnprocessableError("public_base_url must use https (http is allowed for localhost)")
    return f"{parts.scheme}://{parts.netloc}"


def _client_config(
    row: OrganizationGoogleApp, cipher: CredentialCipher
) -> GoogleClientConfig | None:
    try:
        secret = cipher.decrypt_text(
            SealedCredentials(bytes(row.encrypted_client_secret), row.encryption_key_id)
        )
    except CredentialError:
        # The key that sealed it was removed: behave as "not configured", never a 500 or a leak.
        logger.warning("organization %s Google app secret cannot be decrypted", row.organization_id)
        return None
    return GoogleClientConfig(
        client_id=row.client_id,
        client_secret=secret,
        redirect_uri=redirect_uri_for(row.public_base_url),
    )


class OrgConnectors:
    """Connectors for one organization: its own Google app first, then the server's environment."""

    def __init__(
        self,
        session: Session,
        cipher: CredentialCipher | None,
        http: httpx.Client,
        environment: Mapping[str, Connector],
    ) -> None:
        self._session = session
        self._cipher = cipher
        self._http = http
        self._environment = environment

    def for_organization(self, organization_id: uuid.UUID) -> Mapping[str, Connector]:
        if self._cipher is not None:
            row = self._session.scalars(
                select(OrganizationGoogleApp).where(
                    OrganizationGoogleApp.organization_id == organization_id
                )
            ).one_or_none()
            if row is not None:
                config = _client_config(row, self._cipher)
                if config is not None:
                    return {**self._environment, "gmail": GmailConnector(config, self._http)}
        return self._environment


class GoogleAppService:
    """Read the status (every member) and configure the app (Owner and Admin)."""

    def __init__(
        self,
        session: Session,
        scope: OrgScope,
        cipher: CredentialCipher | None,
        *,
        environment_configured: bool,
    ) -> None:
        self._db = session
        self._scope = scope
        self._cipher = cipher
        self._environment_configured = environment_configured
        self._repo = OrganizationGoogleAppRepository(session, scope)
        self._audit = AuditLogRepository(session, scope)

    def status(self) -> GoogleAppStatus:
        require(self._scope, Permission.INTEGRATIONS_READ)
        can_manage = self._can_manage()
        row = self._repo.current()
        usable = (
            row is not None
            and self._cipher is not None
            and _client_config(row, self._cipher) is not None
        )
        source = (
            "organization" if usable else "environment" if self._environment_configured else "none"
        )
        shown = row if can_manage else None
        return GoogleAppStatus(
            configured=source != "none",
            source=source,
            can_manage=can_manage,
            has_secret=row is not None,
            client_id=shown.client_id if shown else None,
            public_base_url=shown.public_base_url if shown else None,
            redirect_uri=redirect_uri_for(shown.public_base_url) if shown else None,
            updated_at=shown.updated_at if shown else None,
        )

    def _can_manage(self) -> bool:
        try:
            require(self._scope, Permission.INTEGRATIONS_MANAGE)
        except Exception:  # noqa: BLE001 - only the role decides what is shown
            return False
        return True

    def preview_redirect_uri(self, public_base_url: str) -> str:
        require(self._scope, Permission.INTEGRATIONS_MANAGE)
        return redirect_uri_for(normalize_base_url(public_base_url))

    def save(self, body: GoogleAppSave) -> GoogleAppStatus:
        require(self._scope, Permission.INTEGRATIONS_MANAGE)
        base_url = normalize_base_url(body.public_base_url)
        client_id = body.client_id.strip()
        if not client_id:
            raise UnprocessableError("client_id must not be empty")
        row = self._repo.current()
        secret = body.client_secret.get_secret_value().strip() if body.client_secret else ""
        if row is None and not secret:
            raise UnprocessableError("client_secret is required the first time")
        if self._cipher is None:
            raise EncryptionNotConfiguredError("AGENTFLOW_ENCRYPTION_KEYS")
        changes: dict[str, object] = {
            "client_id": client_id,
            "public_base_url": base_url,
            "updated_by_id": self._scope.user_id,
        }
        if secret:
            sealed = self._cipher.encrypt_text(secret)
            changes.update(
                encrypted_client_secret=sealed.ciphertext, encryption_key_id=sealed.key_id
            )
        if row is None:
            row = self._repo.add(**changes)
            action = "google_app.configured"
        else:
            self._repo.update(row.id, **changes)
            action = "google_app.updated"
        self._audit.record(
            action,
            "google_app",
            resource_id=row.id,
            details={
                "client_id": client_id,
                "public_base_url": base_url,
                "client_secret_changed": bool(secret),
            },
        )
        self._db.commit()
        return self.status()

    def remove(self) -> None:
        require(self._scope, Permission.INTEGRATIONS_MANAGE)
        row = self._repo.current()
        if row is None:
            raise NotFoundError("google app")
        self._repo.delete(row.id)
        self._audit.record("google_app.removed", "google_app", resource_id=row.id)
        self._db.commit()
