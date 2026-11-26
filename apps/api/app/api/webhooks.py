import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from agentflow_integrations import CredentialCipher
from app.api.dependencies import get_cipher, get_clock, get_db_session, get_org_scope, get_settings
from app.core.config import Settings
from app.repositories.scoped import OrgScope
from app.schemas.webhooks import WebhookCreate, WebhookResponse, WebhookRotate, WebhookWithSecret
from app.services.auth import Clock
from app.services.webhooks import WebhookManagementService

org_router = APIRouter(prefix="/organizations/{organization_id}/webhooks", tags=["webhooks"])


def get_webhook_service(
    scope: Annotated[OrgScope, Depends(get_org_scope)],
    session: Annotated[Session, Depends(get_db_session)],
    clock: Annotated[Clock, Depends(get_clock)],
    cipher: Annotated[CredentialCipher | None, Depends(get_cipher)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> WebhookManagementService:
    return WebhookManagementService(session, scope, clock, cipher, settings.public_base_url)


ServiceDep = Annotated[WebhookManagementService, Depends(get_webhook_service)]


@org_router.post("", response_model=WebhookWithSecret, status_code=status.HTTP_201_CREATED)
def create_webhook(body: WebhookCreate, service: ServiceDep) -> WebhookWithSecret:
    """Creates the webhook. The response is the only time its secret is ever shown."""
    return service.create(body)


@org_router.get("", response_model=list[WebhookResponse])
def list_webhooks(service: ServiceDep) -> list[WebhookResponse]:
    return service.list_webhooks()


@org_router.get("/{webhook_id}", response_model=WebhookResponse)
def get_webhook(webhook_id: uuid.UUID, service: ServiceDep) -> WebhookResponse:
    return service.get(webhook_id)


@org_router.post("/{webhook_id}/rotate", response_model=WebhookWithSecret)
def rotate_webhook(
    webhook_id: uuid.UUID, service: ServiceDep, body: WebhookRotate | None = None
) -> WebhookWithSecret:
    """A new secret (shown once). The old one stays valid for ``overlap_seconds`` (default 24 h)."""
    return service.rotate(webhook_id, body or WebhookRotate())


@org_router.post("/{webhook_id}/disable", response_model=WebhookResponse)
def disable_webhook(webhook_id: uuid.UUID, service: ServiceDep) -> WebhookResponse:
    return service.disable(webhook_id)


@org_router.post("/{webhook_id}/enable", response_model=WebhookResponse)
def enable_webhook(webhook_id: uuid.UUID, service: ServiceDep) -> WebhookResponse:
    return service.enable(webhook_id)


@org_router.delete("/{webhook_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_webhook(webhook_id: uuid.UUID, service: ServiceDep) -> Response:
    service.delete(webhook_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
