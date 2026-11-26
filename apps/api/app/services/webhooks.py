"""Managing webhook triggers (ADR-028): create, view, rotate, disable, enable and delete.

The secret is generated here, sealed with the ADR-013 cipher and returned exactly once (create and
rotate). No read path ever returns it, and audit entries never contain it.
"""

import datetime as dt
import uuid
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agentflow_integrations import CredentialCipher
from app.models import Webhook
from app.repositories.billing import BillingRepository
from app.repositories.scoped import (
    AuditLogRepository,
    OrgScope,
    WorkflowRepository,
    WorkflowVersionRepository,
)
from app.repositories.webhooks import WebhookRepository
from app.schemas.webhooks import WebhookCreate, WebhookResponse, WebhookRotate, WebhookWithSecret
from app.services.auth import Clock
from app.services.authorization import Permission, require
from app.services.errors import (
    ConflictError,
    IntegrationNotConfiguredError,
    NotFoundError,
    QuotaExceededError,
    UnprocessableError,
)
from app.services.plans import plan_for
from app.services.webhook_signing import new_public_id, new_secret

WEBHOOKS_RESOURCE = "webhooks"
MAX_WEBHOOKS_PER_ORGANIZATION = 25  # all plans; live webhooks including disabled ones
WEBHOOK_NODE_TYPE = "trigger.webhook"


def webhook_trigger_count(definition: dict[str, Any]) -> int:
    nodes = definition.get("nodes")
    if not isinstance(nodes, list):
        return 0
    return sum(1 for n in nodes if isinstance(n, dict) and n.get("type") == WEBHOOK_NODE_TYPE)


class WebhookManagementService:
    def __init__(
        self,
        session: Session,
        scope: OrgScope,
        clock: Clock,
        cipher: CredentialCipher | None,
        base_url: str,
    ) -> None:
        self._db = session
        self._scope = scope
        self._clock = clock
        self._cipher = cipher
        self._base_url = base_url.rstrip("/")
        self._webhooks = WebhookRepository(session, scope)
        self._workflows = WorkflowRepository(session, scope)
        self._versions = WorkflowVersionRepository(session, scope)
        self._audit = AuditLogRepository(session, scope)

    # --- reads ---------------------------------------------------------------------------------

    def list_webhooks(self) -> list[WebhookResponse]:
        require(self._scope, Permission.WEBHOOKS_READ)
        return [self._response(w) for w in self._webhooks.list_live()]

    def get(self, webhook_id: uuid.UUID) -> WebhookResponse:
        require(self._scope, Permission.WEBHOOKS_READ)
        return self._response(self._load(webhook_id))

    # --- writes --------------------------------------------------------------------------------

    def create(self, body: WebhookCreate) -> WebhookWithSecret:
        require(self._scope, Permission.WEBHOOKS_MANAGE)
        cipher = self._require_cipher()
        workflow = self._workflows.get(body.workflow_id)
        if workflow is None:
            raise NotFoundError("workflow")
        if workflow.archived_at is not None:
            raise ConflictError("archived workflows cannot receive webhooks")
        self._require_webhook_trigger(workflow.id, body.workflow_version_id)
        if self._webhooks.find_by_name(body.name) is not None:
            raise ConflictError("a webhook with that name already exists")
        used = self._webhooks.count_live()
        if used >= MAX_WEBHOOKS_PER_ORGANIZATION:
            raise QuotaExceededError(
                WEBHOOKS_RESOURCE, MAX_WEBHOOKS_PER_ORGANIZATION, used, self._plan_key()
            )
        secret = new_secret()
        sealed = cipher.encrypt_text(secret)
        try:
            with self._db.begin_nested():
                row = self._webhooks.add(
                    workflow_id=workflow.id,
                    workflow_version_id=body.workflow_version_id,
                    name=body.name,
                    public_id=new_public_id(),
                    encrypted_secret=sealed.ciphertext,
                    encryption_key_id=sealed.key_id,
                    rate_limit_per_minute=body.rate_limit_per_minute,
                    created_by_id=self._scope.user_id,
                )
        except IntegrityError as exc:  # a concurrent create took the name
            raise ConflictError("a webhook with that name already exists") from exc
        self._audit.record(
            "webhook.created",
            "webhook",
            resource_id=row.id,
            details={"webhook_id": str(row.id), "workflow_id": str(workflow.id), "name": row.name},
        )
        self._db.commit()
        return WebhookWithSecret(**self._response(row).model_dump(), secret=secret)

    def rotate(self, webhook_id: uuid.UUID, body: WebhookRotate) -> WebhookWithSecret:
        require(self._scope, Permission.WEBHOOKS_MANAGE)
        cipher = self._require_cipher()
        row = self._load_for_update(webhook_id)
        now = self._clock()
        secret = new_secret()
        sealed = cipher.encrypt_text(secret)
        if body.overlap_seconds > 0:
            # The current secret stays valid for the overlap; an earlier previous secret (from a
            # rotation still inside its window) is dropped at once.
            row.previous_encrypted_secret = row.encrypted_secret
            row.previous_key_id = row.encryption_key_id
            row.previous_valid_until = now + dt.timedelta(seconds=body.overlap_seconds)
        else:
            row.previous_encrypted_secret = None
            row.previous_key_id = None
            row.previous_valid_until = None
        row.encrypted_secret = sealed.ciphertext
        row.encryption_key_id = sealed.key_id
        row.rotated_at = now
        self._audit.record(
            "webhook.secret_rotated",
            "webhook",
            resource_id=row.id,
            details={"webhook_id": str(row.id), "overlap_seconds": body.overlap_seconds},
        )
        self._db.commit()
        return WebhookWithSecret(**self._response(row).model_dump(), secret=secret)

    def disable(self, webhook_id: uuid.UUID) -> WebhookResponse:
        return self._set_disabled(webhook_id, disabled=True)

    def enable(self, webhook_id: uuid.UUID) -> WebhookResponse:
        return self._set_disabled(webhook_id, disabled=False)

    def delete(self, webhook_id: uuid.UUID) -> None:
        require(self._scope, Permission.WEBHOOKS_MANAGE)
        row = self._load_for_update(webhook_id)
        row.deleted_at = self._clock()
        self._audit.record(
            "webhook.deleted", "webhook", resource_id=row.id, details={"webhook_id": str(row.id)}
        )
        self._db.commit()

    # --- internals -----------------------------------------------------------------------------

    def _set_disabled(self, webhook_id: uuid.UUID, *, disabled: bool) -> WebhookResponse:
        require(self._scope, Permission.WEBHOOKS_MANAGE)
        row = self._load_for_update(webhook_id)
        row.disabled_at = self._clock() if disabled else None
        self._audit.record(
            "webhook.disabled" if disabled else "webhook.enabled",
            "webhook",
            resource_id=row.id,
            details={"webhook_id": str(row.id)},
        )
        self._db.commit()
        return self._response(row)

    def _require_cipher(self) -> CredentialCipher:
        if self._cipher is None:
            raise IntegrationNotConfiguredError("no encryption key configured")
        return self._cipher

    def _plan_key(self) -> str:
        subscription = BillingRepository(self._db).get_subscription(self._scope.organization_id)
        return plan_for(subscription.plan_key if subscription else "free").key.value

    def _require_webhook_trigger(
        self, workflow_id: uuid.UUID, version_id: uuid.UUID | None
    ) -> None:
        """The target version (pinned, else the latest) must have exactly one webhook trigger."""
        if version_id is not None:
            version = self._versions.get(version_id)
            if version is None or version.workflow_id != workflow_id:
                raise NotFoundError("workflow version")
        else:
            version = self._versions.latest_for_workflow(workflow_id)
            if version is None:
                raise ConflictError("workflow has no versions")
        if webhook_trigger_count(version.definition) != 1:
            raise UnprocessableError(
                "the workflow version must contain exactly one trigger.webhook node"
            )

    def _load(self, webhook_id: uuid.UUID) -> Webhook:
        row = self._webhooks.get(webhook_id)
        if row is None:
            raise NotFoundError("webhook")
        return row

    def _load_for_update(self, webhook_id: uuid.UUID) -> Webhook:
        row = self._webhooks.get_for_update(webhook_id)
        if row is None:
            raise NotFoundError("webhook")
        return row

    def _response(self, row: Webhook) -> WebhookResponse:
        return WebhookResponse(
            id=row.id,
            workflow_id=row.workflow_id,
            workflow_version_id=row.workflow_version_id,
            name=row.name,
            public_id=row.public_id,
            url=f"{self._base_url}/hooks/{row.public_id}",
            enabled=row.disabled_at is None,
            rate_limit_per_minute=row.rate_limit_per_minute,
            previous_valid_until=row.previous_valid_until,
            last_delivery_at=row.last_delivery_at,
            created_at=row.created_at,
            rotated_at=row.rotated_at,
        )
