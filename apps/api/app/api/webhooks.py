import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from agentflow_integrations import CredentialCipher
from app.api.dependencies import (
    get_cipher,
    get_clock,
    get_db_session,
    get_execution_dispatcher,
    get_org_scope,
    get_settings,
    get_trace_id,
)
from app.api.rate_limits import check_limit
from app.core.config import Settings
from app.core.rate_limit import RateLimiter
from app.models import Webhook
from app.repositories.scoped import OrgScope
from app.schemas.webhooks import (
    DeliveryAccepted,
    WebhookCreate,
    WebhookResponse,
    WebhookRotate,
    WebhookWithSecret,
)
from app.services.auth import Clock
from app.services.executions import ExecutionDispatcher
from app.services.webhook_delivery import DeliveryRefused, WebhookDeliveryService
from app.services.webhook_signing import (
    MAX_BODY_BYTES,
    InvalidPayloadError,
    parse_payload,
    valid_idempotency_key,
)
from app.services.webhooks import WebhookManagementService

TIMESTAMP_HEADER = "X-AgentFlow-Timestamp"
SIGNATURE_HEADER = "X-AgentFlow-Signature"
IDEMPOTENCY_HEADER = "Idempotency-Key"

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


# --- the public delivery endpoint (ADR-028) ----------------------------------------------------
# Called by external systems, not by a user: authenticated by the request signature alone, so it
# is listed as an exception in the "every route requires authentication" tests.
hooks_router = APIRouter(tags=["webhooks"])


def _refusal(refused: DeliveryRefused) -> JSONResponse:
    return JSONResponse(
        {"detail": refused.detail, "code": refused.code, **refused.extra},
        status_code=refused.status,
        headers=refused.headers,
    )


def _require_json(request: Request) -> None:
    """415 unless the media type is application/json (a ``charset=utf-8`` parameter is fine)."""
    media, _, params = request.headers.get("content-type", "").partition(";")
    charset = params.strip().lower().removeprefix("charset=").strip('"') if params.strip() else ""
    if media.strip().lower() != "application/json" or charset not in ("", "utf-8"):
        raise DeliveryRefused(415, "unsupported_media_type", "unsupported media type")


async def _read_capped(request: Request, limit: int) -> bytes:
    """The body, refusing (413) as soon as it is known to exceed ``limit``: by Content-Length
    before reading anything, and by counting while streaming. At most ``limit`` plus one chunk is
    ever buffered, and the rest of an oversized body is not read."""
    declared = request.headers.get("content-length")
    if declared is not None:
        if not declared.isdigit():
            raise DeliveryRefused(400, "invalid_payload", "invalid payload")
        if int(declared) > limit:
            raise DeliveryRefused(413, "payload_too_large", "payload too large")
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            raise DeliveryRefused(413, "payload_too_large", "payload too large")
        chunks.append(chunk)
    return b"".join(chunks)


def _per_webhook_limit(request: Request, webhook: Webhook) -> None:
    """429 once a webhook has had its allowance of verified requests in the window. Counted only
    after authentication, so a caller who knows just the URL cannot lock the real caller out."""
    limiter: RateLimiter = request.app.state.rate_limiter
    retry_after = limiter.hit(
        f"webhook-delivery:{webhook.id}", limit=webhook.rate_limit_per_minute, window=60.0
    )
    if retry_after is not None:
        raise DeliveryRefused(
            429, "rate_limited", "rate limit exceeded", headers={"Retry-After": str(retry_after)}
        )


@hooks_router.post("/hooks/{public_id}", response_model=DeliveryAccepted, status_code=202)
async def receive_delivery(
    public_id: str,
    request: Request,
    session: Annotated[Session, Depends(get_db_session)],
    clock: Annotated[Clock, Depends(get_clock)],
    settings: Annotated[Settings, Depends(get_settings)],
    cipher: Annotated[CredentialCipher | None, Depends(get_cipher)],
    dispatcher: Annotated[ExecutionDispatcher, Depends(get_execution_dispatcher)],
    trace_id: Annotated[str, Depends(get_trace_id)],
) -> JSONResponse:
    service = WebhookDeliveryService(
        session, clock, cipher, dispatcher, settings.execution_timeout_seconds
    )
    check_limit(request, "hooks")  # coarse per-source limit, before any lookup (production only)
    try:
        webhook = await run_in_threadpool(service.resolve, public_id)
        _require_json(request)
        body = await _read_capped(request, MAX_BODY_BYTES)
        timestamp = request.headers.get(TIMESTAMP_HEADER)
        signature = request.headers.get(SIGNATURE_HEADER)
        await run_in_threadpool(
            lambda: service.authenticate(
                webhook, timestamp_header=timestamp, signature_header=signature, body=body
            )
        )
        _per_webhook_limit(request, webhook)
        try:
            payload = parse_payload(body)
        except InvalidPayloadError:
            await run_in_threadpool(service.reject, webhook, "invalid_payload")
            raise DeliveryRefused(400, "invalid_payload", "invalid payload") from None
        idempotency_key = request.headers.get(IDEMPOTENCY_HEADER)
        if idempotency_key is not None and not valid_idempotency_key(idempotency_key):
            raise DeliveryRefused(400, "invalid_idempotency_key", "invalid idempotency key")
        accepted = await run_in_threadpool(
            lambda: service.accept(
                webhook,
                payload=payload,
                body=body,
                timestamp_header=timestamp or "",
                signature_header=signature or "",
                idempotency_key=idempotency_key,
                trace_id=trace_id,
            )
        )
    except DeliveryRefused as refused:
        return _refusal(refused)
    return JSONResponse(
        {"execution_id": str(accepted.execution_id), "status": accepted.status},
        status_code=status.HTTP_202_ACCEPTED,
        headers={"Idempotency-Replayed": "true"} if accepted.replayed else None,
    )
