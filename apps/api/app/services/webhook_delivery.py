"""Receiving one signed webhook delivery (ADR-028).

The order is fixed and matters: resolve the webhook (404), authenticate (one generic 401), then
anything that costs state or money. A request that fails authentication causes no database write
and no audit entry, so an unauthenticated caller can neither fill the audit log nor consume the
real caller's budgets.

Secrets, signatures, idempotency keys and bodies are never logged or stored in the clear: the
database holds only the SHA-256 forms in ``webhook_deliveries``.
"""

import datetime as dt
import logging
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentflow_integrations import CredentialCipher, CredentialError, SealedCredentials
from app.models import Webhook, WorkflowExecution
from app.models.enums import ActorType, Role
from app.repositories.scoped import (
    AuditLogRepository,
    OrgScope,
    WorkflowRepository,
    WorkflowVersionRepository,
)
from app.repositories.webhooks import DeliveryRepository, find_by_public_id
from app.services.auth import Clock
from app.services.errors import DispatchError, QuotaExceededError
from app.services.executions import ExecutionDispatcher, ExecutionService
from app.services.webhook_signing import sha256_hex, verify_signature

logger = logging.getLogger(__name__)

# A webhook has no user. The scope needs one only for the fields a webhook start never writes.
NO_USER = uuid.UUID(int=0)
REPLAY_RETENTION = dt.timedelta(minutes=10)  # twice the timestamp tolerance
IDEMPOTENCY_RETENTION = dt.timedelta(hours=24)
CONCURRENCY_RESOURCES = {"concurrent_executions"}  # clears when a run finishes: 429, not 402


class DeliveryRefused(Exception):  # noqa: N818 - a response, not an error
    """The delivery is answered with a fixed status and code. The detail is a fixed phrase."""

    def __init__(
        self,
        status: int,
        code: str,
        detail: str,
        headers: dict[str, str] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.detail = detail
        self.headers = headers or {}
        self.extra = extra or {}


def not_found() -> DeliveryRefused:
    return DeliveryRefused(404, "not_found", "not found")


def unauthorized() -> DeliveryRefused:
    # One answer for every authentication failure: same body, same headers, whatever failed.
    return DeliveryRefused(401, "unauthorized", "unauthorized")


@dataclass(frozen=True)
class Accepted:
    execution_id: uuid.UUID
    status: str
    replayed: bool = False  # an Idempotency-Key retry: the original execution, nothing new


class WebhookDeliveryService:
    def __init__(
        self,
        session: Session,
        clock: Clock,
        cipher: CredentialCipher | None,
        dispatcher: ExecutionDispatcher,
        timeout_seconds: int,
    ) -> None:
        self._db = session
        self._clock = clock
        self._cipher = cipher
        self._dispatcher = dispatcher
        self._timeout_seconds = timeout_seconds

    def resolve(self, public_id: str) -> Webhook:
        """The enabled webhook of a live Workflow; anything else is the same 404."""
        webhook = find_by_public_id(self._db, public_id)
        if webhook is None or webhook.disabled_at is not None:
            raise not_found()
        workflow = WorkflowRepository(self._db, self._scope(webhook)).get(webhook.workflow_id)
        if workflow is None or workflow.archived_at is not None:
            raise not_found()
        return webhook

    def authenticate(
        self,
        webhook: Webhook,
        *,
        timestamp_header: str | None,
        signature_header: str | None,
        body: bytes,
    ) -> None:
        now = self._clock()
        try:
            secrets_in_force = self._secrets_in_force(webhook, now)
        except CredentialError:
            # The cipher key is gone or wrong. Alert-worthy, but the caller only sees a 401.
            logger.error("webhook secret cannot be decrypted (check AGENTFLOW_ENCRYPTION_KEYS)")
            raise unauthorized() from None
        if not verify_signature(
            secrets_in_force,
            timestamp_header=timestamp_header,
            signature_header=signature_header,
            body=body,
            now=now.timestamp(),
        ):
            raise unauthorized()
        # A request whose signature was already used is refused here, before it can count against
        # the rate limit: a captured request must not be a way to exhaust the real caller's budget.
        replay_key = sha256_hex(
            (timestamp_header or "").encode(), (signature_header or "").encode()
        )
        if DeliveryRepository(self._db, webhook).replay_seen(replay_key, now):
            raise unauthorized()

    def reject(self, webhook: Webhook, reason: str) -> None:
        """Audit an authenticated delivery that was refused (never the payload or any secret)."""
        self._db.rollback()
        AuditLogRepository(self._db, self._scope(webhook)).add(
            actor_user_id=None,
            actor_type=ActorType.SYSTEM.value,
            action="webhook.delivery_rejected",
            resource_type="webhook",
            resource_id=webhook.id,
            details={"webhook_id": str(webhook.id), "reason": reason},
        )
        self._db.commit()

    def accept(
        self,
        webhook: Webhook,
        *,
        payload: dict[str, Any],
        body: bytes,
        timestamp_header: str,
        signature_header: str,
        idempotency_key: str | None,
        trace_id: str,
    ) -> Accepted:
        now = self._clock()
        scope = self._scope(webhook)
        deliveries = DeliveryRepository(self._db, webhook)
        replay_key = sha256_hex(timestamp_header.encode(), signature_header.encode())
        request_hash = sha256_hex(body)
        key_hash = None if idempotency_key is None else sha256_hex(idempotency_key.encode())
        deliveries.purge_expired(now)  # an expired key is free to use again
        claim = deliveries.claim(
            replay_key=replay_key,
            idempotency_key_hash=key_hash,
            request_hash=request_hash,
            received_at=now,
            expires_at=now + (IDEMPOTENCY_RETENTION if key_hash else REPLAY_RETENTION),
        )
        if claim is None:
            return self._already_claimed(deliveries, replay_key, key_hash, request_hash)
        version_id = webhook.workflow_version_id or self._latest_version(webhook, scope)

        def link(row: WorkflowExecution) -> None:
            deliveries.get(claim).execution_id = row.id
            webhook.last_delivery_at = now

        executions = ExecutionService(
            self._db, scope, self._clock, self._dispatcher, self._timeout_seconds
        )
        try:
            response = executions.launch(
                webhook.workflow_id,
                version_id,
                payload,
                trace_id=trace_id,
                webhook_id=webhook.id,
                before_commit=link,
            )
        except QuotaExceededError as exc:
            self.reject(webhook, "quota_exceeded")  # rolls back: no claim, no row
            raise DeliveryRefused(
                429 if exc.resource in CONCURRENCY_RESOURCES else 402,
                "quota_exceeded",
                f"plan limit reached: {exc.resource}",
                extra={
                    "resource": exc.resource,
                    "limit": exc.limit,
                    "used": exc.used,
                    "plan": exc.plan,
                },
            ) from None
        except DispatchError:
            raise DeliveryRefused(503, "dispatch_failed", "execution engine unavailable") from None
        return Accepted(response.id, response.status)

    def _already_claimed(
        self,
        deliveries: DeliveryRepository,
        replay_key: str,
        key_hash: str | None,
        request_hash: str,
    ) -> Accepted:
        """The claim insert found the replay key or the idempotency key taken.

        An exact replay of a signed request is a 401. A retry under a known Idempotency-Key (a new
        signature) is answered with the ORIGINAL execution, or 409 if the body differs.
        """
        try:
            if deliveries.replay_seen(replay_key, self._clock()):
                raise unauthorized()
            original = None if key_hash is None else deliveries.by_idempotency_key(key_hash)
            if original is None or original.execution_id is None:
                raise unauthorized()  # cannot happen in practice; never guess
            if original.request_hash != request_hash:
                raise DeliveryRefused(409, "idempotency_conflict", "idempotency conflict")
            status = self._db.scalar(
                select(WorkflowExecution.status).where(
                    WorkflowExecution.id == original.execution_id
                )
            )
            return Accepted(original.execution_id, status or "PENDING", replayed=True)
        finally:
            self._db.rollback()  # nothing was written: release the transaction

    # --- internals -----------------------------------------------------------------------------

    @staticmethod
    def _scope(webhook: Webhook) -> OrgScope:
        return OrgScope(webhook.organization_id, NO_USER, Role.EDITOR)

    def _latest_version(self, webhook: Webhook, scope: OrgScope) -> uuid.UUID:
        version = WorkflowVersionRepository(self._db, scope).latest_for_workflow(
            webhook.workflow_id
        )
        if version is None:
            raise not_found()
        return version.id

    def _secrets_in_force(self, webhook: Webhook, now: dt.datetime) -> list[str]:
        """The current secret, then the previous one while its overlap window lasts."""
        if self._cipher is None:
            raise CredentialError("no encryption key configured")
        secrets = [
            self._cipher.decrypt_text(
                SealedCredentials(bytes(webhook.encrypted_secret), webhook.encryption_key_id)
            )
        ]
        if (
            webhook.previous_encrypted_secret is not None
            and webhook.previous_key_id is not None
            and webhook.previous_valid_until is not None
            and webhook.previous_valid_until > now
        ):
            secrets.append(
                self._cipher.decrypt_text(
                    SealedCredentials(
                        bytes(webhook.previous_encrypted_secret), webhook.previous_key_id
                    )
                )
            )
        return secrets
