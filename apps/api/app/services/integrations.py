"""External integration connections (ADR-013): connect via OAuth, store, refresh, revoke.

Security properties enforced here:
- `state` is stored only as a SHA-256 hash, is single use, expires, and is bound to the user and
  organization that started the flow; the PKCE verifier is stored encrypted.
- A connection is personal (ADR-033): only its owner (``connected_by_id``) may use it. Admins and
  Owners may see that it exists and revoke it, never use it.
- Tokens exist in plaintext only in memory. The database holds Fernet ciphertext, and nothing in
  this module logs, returns or raises a token.
"""

import datetime as dt
import logging
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentflow_integrations import (
    ConnectorError,
    CredentialCipher,
    CredentialError,
    EmailMessage,
    EmailMetadata,
    ErrorCode,
    SealedCredentials,
    TokenSet,
    generate_pkce,
    generate_state,
)
from agentflow_integrations.connector import Connector
from agentflow_integrations.mail import MailConnector
from app.models import IntegrationConnection, User
from app.models.enums import ConnectionStatus, IntegrationProvider
from app.repositories.auth import OAuthStateRepository
from app.repositories.errors import NotAMemberError
from app.repositories.identity import IdentityRepository
from app.repositories.scoped import AuditLogRepository, IntegrationConnectionRepository, OrgScope
from app.schemas.integrations import ConnectionResponse
from app.services.auth import Clock
from app.services.authorization import Permission, require
from app.services.errors import (
    ConnectionUnusableError,
    CredentialsUnreadableError,
    GoogleAppNotConfiguredError,
    InsufficientGrantError,
    IntegrationNotConfiguredError,
    InvalidOAuthStateError,
    NotFoundError,
    PermissionDeniedError,
)
from app.services.quotas import QuotaService
from app.services.tokens import hash_token, new_opaque_token

logger = logging.getLogger(__name__)
ConnectorRegistry = Mapping[str, Connector]


@dataclass(frozen=True)
class StartedAuthorization:
    """The provider URL plus the secret that binds the flow to the browser that started it."""

    authorization_url: str
    browser_binding: str  # goes into an HttpOnly cookie named `binding_cookie_name(state)`
    state_hash: str


def binding_cookie_name(state_hash: str) -> str:
    """One cookie per pending flow, so two tabs connecting at once do not clobber each other."""
    return f"af_oauth_{state_hash[:16]}"


def to_response(
    row: IntegrationConnection, *, viewer_id: uuid.UUID, owner_email: str | None = None
) -> ConnectionResponse:
    return ConnectionResponse(
        mine=row.connected_by_id == viewer_id,
        owner_email=owner_email,
        id=row.id,
        provider=row.provider,
        external_account_id=row.external_account_id,
        status=row.status,
        scopes=list(row.scopes),
        connected_by_id=row.connected_by_id,
        last_checked_at=row.last_checked_at,
        created_at=row.created_at,
    )


def _connector_for(
    connectors: ConnectorRegistry, cipher: CredentialCipher | None, provider: str
) -> tuple[Connector, CredentialCipher]:
    """Unknown provider is a 404; a known provider that is not set up on this server is a 503."""
    if provider not in {p.value for p in IntegrationProvider}:
        raise NotFoundError("provider")
    connector = connectors.get(provider)
    if connector is None:
        raise GoogleAppNotConfiguredError(provider)  # ADR-033: an Admin has not set the app up
    if cipher is None:
        raise IntegrationNotConfiguredError(provider)
    return connector, cipher


class ConnectionService:
    """Connections of one organization, acting as the member in `scope`."""

    def __init__(
        self,
        session: Session,
        scope: OrgScope,
        clock: Clock,
        connectors: ConnectorRegistry,
        cipher: CredentialCipher | None,
        state_ttl: dt.timedelta,
    ) -> None:
        self._db = session
        self._scope = scope
        self._clock = clock
        self._connectors = connectors
        self._cipher = cipher
        self._state_ttl = state_ttl
        self._repo = IntegrationConnectionRepository(session, scope)
        self._audit = AuditLogRepository(session, scope)

    def start_connect(
        self, provider: str, *, reauthorize: uuid.UUID | None = None
    ) -> StartedAuthorization:
        """Begin an authorization. `reauthorize` names an existing, live connection to refresh:
        that does not take a new integration slot, so the plan limit does not block it (the
        callback still enforces the limit if a different account is authorized)."""
        require(self._scope, Permission.INTEGRATIONS_CONNECT)
        connector, cipher = _connector_for(self._connectors, self._cipher, provider)
        existing: IntegrationConnection | None = None
        if reauthorize is not None:
            existing = self._row(reauthorize)  # foreign or unknown ids are a 404
            if existing.connected_by_id != self._scope.user_id:
                raise NotFoundError("integration connection")  # only one's own can be refreshed
            if existing.provider != provider:
                raise NotFoundError("integration connection")
        if existing is None or existing.status == ConnectionStatus.REVOKED.value:
            QuotaService(self._db, self._scope.organization_id, self._clock).admit_integration()
        state, pkce = generate_state(), generate_pkce()
        sealed = cipher.encrypt_text(pkce.verifier)
        binding = new_opaque_token()
        OAuthStateRepository(self._db).create(
            organization_id=self._scope.organization_id,
            user_id=self._scope.user_id,
            provider=provider,
            state_hash=hash_token(state),
            encrypted_code_verifier=sealed.ciphertext,
            encryption_key_id=sealed.key_id,
            expires_at=self._clock() + self._state_ttl,
            browser_binding_hash=hash_token(binding),
        )
        self._db.commit()
        return StartedAuthorization(
            authorization_url=connector.authorization_url(
                state=state, code_challenge=pkce.challenge
            ),
            browser_binding=binding,
            state_hash=hash_token(state),
        )

    def _can_see_all(self) -> bool:
        try:
            require(self._scope, Permission.INTEGRATIONS_MANAGE)
        except PermissionDeniedError:
            return False
        return True

    def _present(self, rows: list[IntegrationConnection]) -> list[ConnectionResponse]:
        """Owners' emails are shown to Admins and Owners only."""
        emails: dict[uuid.UUID, str] = {}
        if self._can_see_all() and rows:
            ids = {row.connected_by_id for row in rows}
            emails = {
                user_id: email
                for user_id, email in self._db.execute(
                    select(User.id, User.email).where(User.id.in_(ids))
                )
            }
        viewer = self._scope.user_id
        return [
            to_response(row, viewer_id=viewer, owner_email=emails.get(row.connected_by_id))
            for row in rows
        ]

    def list_connections(self, *, mine_only: bool = False) -> list[ConnectionResponse]:
        """The caller's own connections; Admins and Owners also see everyone's (never use them)."""
        require(self._scope, Permission.INTEGRATIONS_READ)
        if mine_only or not self._can_see_all():
            return self._present(list(self._repo.owned_by(self._scope.user_id)))
        return self._present(list(self._repo.list(limit=1000)))

    def get(self, connection_id: uuid.UUID) -> ConnectionResponse:
        require(self._scope, Permission.INTEGRATIONS_READ)
        row = self._row(connection_id)
        if row.connected_by_id != self._scope.user_id and not self._can_see_all():
            raise NotFoundError("integration connection")  # someone else's: not even confirmed
        return self._present([row])[0]

    def _row(self, connection_id: uuid.UUID) -> IntegrationConnection:
        row = self._repo.get(connection_id)  # scoped to the organization: foreign ids are None
        if row is None:
            raise NotFoundError("integration connection")
        return row

    def _own_row(self, connection_id: uuid.UUID) -> IntegrationConnection:
        """A connection the caller may USE: only the owner, whatever the role."""
        row = self._row(connection_id)
        if row.connected_by_id != self._scope.user_id:
            if self._can_see_all():
                raise PermissionDeniedError("only the owner of a connection may use it")
            raise NotFoundError("integration connection")
        return row

    # -- using a connection -------------------------------------------------------------------
    def _open(self, row: IntegrationConnection) -> tuple[Connector, CredentialCipher, TokenSet]:
        """Decrypt the credentials and refresh them first if they are (about to be) expired."""
        if row.status in (ConnectionStatus.EXPIRED.value, ConnectionStatus.REVOKED.value):
            raise ConnectionUnusableError(row.status)
        connector, cipher = _connector_for(self._connectors, self._cipher, row.provider)
        try:
            tokens = cipher.unseal(
                SealedCredentials(bytes(row.encrypted_credentials), row.encryption_key_id)
            )
        except CredentialError as exc:
            # Typically the key that sealed this row was removed from configuration.
            logger.warning("connection %s credentials cannot be decrypted", row.id)
            raise CredentialsUnreadableError(row.status) from exc
        now = self._clock()
        if tokens.is_expired(now):
            try:
                tokens = connector.refresh(tokens, now)
            except ConnectorError as exc:
                if exc.code is ErrorCode.AUTH_EXPIRED:
                    self._mark_expired(row)
                    raise ConnectionUnusableError("refresh rejected") from exc
                raise
            self._store(row, cipher, tokens)
        return connector, cipher, tokens

    def _store(
        self, row: IntegrationConnection, cipher: CredentialCipher, tokens: TokenSet
    ) -> None:
        sealed = cipher.seal(tokens)  # always the active key, so rotation completes lazily
        self._repo.update(
            row.id, encrypted_credentials=sealed.ciphertext, encryption_key_id=sealed.key_id
        )
        self._db.commit()

    def _mark_expired(self, row: IntegrationConnection) -> None:
        self._repo.update(
            row.id,
            status=ConnectionStatus.EXPIRED.value,
            details={"last_error": ErrorCode.AUTH_EXPIRED.value},
        )
        self._db.commit()

    def _mail(
        self, connection_id: uuid.UUID
    ) -> tuple[IntegrationConnection, MailConnector, TokenSet]:
        # Mailbox content belongs to the person who connected it (ADR-033): nobody else may read
        # it, not even an Admin or Owner.
        require(self._scope, Permission.INTEGRATIONS_CONNECT)
        row = self._own_row(connection_id)
        connector, _, tokens = self._open(row)
        if not isinstance(connector, MailConnector):
            raise ConnectorError(ErrorCode.INVALID_REQUEST, "connection is not a mail connection")
        return row, connector, tokens

    def _guarded[T](self, row: IntegrationConnection, call: Callable[[], T]) -> T:
        try:
            return call()
        except ConnectorError as exc:
            if exc.code is ErrorCode.AUTH_EXPIRED:
                self._mark_expired(row)
                raise ConnectionUnusableError("provider rejected the credentials") from exc
            raise

    def list_unread(self, connection_id: uuid.UUID, *, limit: int) -> list[EmailMetadata]:
        """Metadata of unread messages (untrusted data: see agentflow_integrations.mail)."""
        row, connector, tokens = self._mail(connection_id)
        return self._guarded(row, lambda: connector.list_unread(tokens, limit=limit))

    def read_message(self, connection_id: uuid.UUID, message_id: str) -> EmailMessage:
        row, connector, tokens = self._mail(connection_id)
        return self._guarded(row, lambda: connector.get_message(tokens, message_id))

    def check(self, connection_id: uuid.UUID) -> ConnectionResponse:
        """Probe the provider and record the outcome as the connection's status."""
        require(self._scope, Permission.INTEGRATIONS_CONNECT)
        row = self._own_row(connection_id)  # probing uses the credentials: owner only
        if row.status in (ConnectionStatus.EXPIRED.value, ConnectionStatus.REVOKED.value):
            return self._present([row])[0]  # needs a reconnect; nothing to probe
        changes: dict[str, Any] = {"last_checked_at": self._clock()}
        try:
            connector, _, tokens = self._open(row)
            self._guarded(row, lambda: connector.check(tokens))
            changes.update(status=ConnectionStatus.ACTIVE.value, details=None)
        except CredentialsUnreadableError:
            raise  # a configuration problem, not a provider verdict: tell the caller
        except ConnectionUnusableError:
            return self._present([row])[0]  # already recorded as expired
        except ConnectorError as exc:
            if not exc.retryable:  # a transient outage keeps the previous status
                changes.update(
                    status=ConnectionStatus.ERROR.value, details={"last_error": exc.code.value}
                )
        self._repo.update(row.id, **changes)
        self._db.commit()
        return self._present([row])[0]

    def disconnect(self, connection_id: uuid.UUID) -> None:
        """Revoke the grant at the provider (best effort) and discard the stored credentials."""
        row = self._row(connection_id)
        by_owner = row.connected_by_id == self._scope.user_id
        if by_owner:
            require(self._scope, Permission.INTEGRATIONS_CONNECT)
        else:
            try:
                require(self._scope, Permission.INTEGRATIONS_MANAGE)  # an Admin may revoke any
            except PermissionDeniedError:
                raise NotFoundError("integration connection") from None
        connector = self._connectors.get(row.provider)
        if connector and self._cipher and row.encrypted_credentials:
            try:
                tokens = self._cipher.unseal(
                    SealedCredentials(bytes(row.encrypted_credentials), row.encryption_key_id)
                )
                connector.revoke(tokens)
            except (ConnectorError, CredentialError):
                # The user wants to disconnect: revoke locally even if Google is unreachable.
                logger.warning("provider revoke failed for connection %s", row.id)
        self._repo.update(
            row.id,
            status=ConnectionStatus.REVOKED.value,
            encrypted_credentials=b"",
            details=None,
        )
        self._audit.record(
            "integration.disconnected",
            "integration_connection",
            resource_id=row.id,
            details={
                "provider": row.provider,
                "owner_id": str(row.connected_by_id),
                "revoked_by_admin": not by_owner,
            },
        )
        self._db.commit()


class OAuthCallbackService:
    """Completes an authorization. Not org-scoped: the validated state supplies user and org."""

    def __init__(
        self,
        session: Session,
        clock: Clock,
        connectors_for: Callable[[uuid.UUID], ConnectorRegistry],
        cipher: CredentialCipher | None,
    ) -> None:
        self._db = session
        self._clock = clock
        self._connectors_for = connectors_for  # the organization's Google app, then the server's
        self._cipher = cipher

    def complete(
        self,
        *,
        provider: str,
        state: str,
        code: str | None,
        provider_error: str | None,
        authenticated_user_id: uuid.UUID | None,
        browser_binding: str | None = None,
    ) -> ConnectionResponse:
        now = self._clock()
        pending = OAuthStateRepository(self._db).consume(
            hash_token(state),
            provider=provider,
            now=now,
            user_id=authenticated_user_id,
            browser_binding_hash=hash_token(browser_binding) if browser_binding else None,
        )
        # Commit now: the state is burned even if everything below fails (no retries/replays).
        self._db.commit()
        if pending is None:
            raise InvalidOAuthStateError("state")
        if provider_error or not code:
            raise InvalidOAuthStateError("provider refused authorization")
        connector, cipher = _connector_for(
            self._connectors_for(pending.organization_id), self._cipher, provider
        )
        try:
            scope = IdentityRepository(self._db).open_scope(
                pending.user_id, pending.organization_id
            )
            require(scope, Permission.INTEGRATIONS_CONNECT)
        except (NotAMemberError, PermissionDeniedError) as exc:
            raise InvalidOAuthStateError("user may no longer connect") from exc
        try:
            verifier = cipher.decrypt_text(
                SealedCredentials(bytes(pending.encrypted_code_verifier), pending.encryption_key_id)
            )
        except CredentialError as exc:  # sealed with a key that has since been removed
            raise InvalidOAuthStateError("state can no longer be used") from exc
        try:
            account = connector.exchange_code(code=code, code_verifier=verifier, now=now)
        except ConnectorError as exc:
            logger.warning("%s code exchange failed: %s (%s)", provider, exc, exc.code.value)
            if exc.code in (ErrorCode.INSUFFICIENT_SCOPE, ErrorCode.MISSING_REFRESH_TOKEN):
                raise InsufficientGrantError(exc.code.value) from exc
            raise InvalidOAuthStateError("code exchange failed") from exc

        sealed = cipher.seal(account.tokens)
        repo = IntegrationConnectionRepository(self._db, scope)
        row = repo.find_account(provider, account.external_account_id, scope.user_id)
        fields = {
            "status": ConnectionStatus.ACTIVE.value,
            "scopes": list(account.tokens.scopes),
            "encrypted_credentials": sealed.ciphertext,
            "encryption_key_id": sealed.key_id,
            "details": None,
            "connected_by_id": scope.user_id,
            "last_checked_at": now,
        }
        if row is None or row.status == ConnectionStatus.REVOKED.value:
            # A new (or reactivated) account takes a slot; refreshing a live one does not. The
            # subscription lock taken here is held until the commit below.
            QuotaService(self._db, scope.organization_id, self._clock).admit_integration()
        if row is None:
            row = repo.add(
                provider=provider, external_account_id=account.external_account_id, **fields
            )
        else:
            repo.update(row.id, **fields)
        AuditLogRepository(self._db, scope).record(
            "integration.connected",
            "integration_connection",
            resource_id=row.id,
            details={"provider": provider},
        )
        self._db.commit()
        return to_response(row, viewer_id=scope.user_id)
