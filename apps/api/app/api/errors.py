from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse

from app.services.errors import (
    ApprovalConflictError,
    AuthenticationError,
    BillingUnavailableError,
    ConflictError,
    ConnectionUnusableError,
    DispatchError,
    GenerationFailedError,
    GenerationUnavailableError,
    IntegrationNotConfiguredError,
    InvalidCursorError,
    InvalidInvitationError,
    InvalidOAuthStateError,
    NotFoundError,
    PermissionDeniedError,
    PayloadTooLargeError,
    QuotaExceededError,
    StreamLimitError,
    UnprocessableError,
    WebhookRejectedError,
)

Handler = Callable[[Request, Exception], Awaitable[JSONResponse]]


def _fixed_response(
    status_code: int, detail: str, headers: dict[str, str] | None = None
) -> Handler:
    """A handler with a constant body, so errors never echo tokens, keys or internal state."""

    async def handle(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"detail": detail}, status_code=status_code, headers=headers)

    return handle


async def _unprocessable(request: Request, exc: Exception) -> JSONResponse:
    # The message is authored by the service (cron, timezone, validation codes): never user data.
    return JSONResponse({"detail": str(exc)}, status_code=status.HTTP_422_UNPROCESSABLE_CONTENT)


# Concurrency limits clear by themselves when a run finishes (429); the others need an upgrade
# or the next billing period (402). The body only ever contains plan facts.
RATE_LIMITED_RESOURCES = {"concurrent_executions"}


async def _quota_exceeded(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, QuotaExceededError):
        raise exc
    code = (
        status.HTTP_429_TOO_MANY_REQUESTS
        if exc.resource in RATE_LIMITED_RESOURCES
        else status.HTTP_402_PAYMENT_REQUIRED
    )
    return JSONResponse(
        {
            "detail": f"plan limit reached: {exc.resource}",
            "code": "quota_exceeded",
            "resource": exc.resource,
            "limit": exc.limit,
            "used": exc.used,
            "plan": exc.plan,
        },
        status_code=code,
    )


async def _approval_conflict(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, ApprovalConflictError):
        raise exc
    return JSONResponse(
        {"detail": "conflict", "code": exc.code}, status_code=status.HTTP_409_CONFLICT
    )


async def _too_many_streams(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        {"detail": str(exc), "code": "too_many_streams"},
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        headers={"Retry-After": "5"},
    )


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(StreamLimitError, _too_many_streams)
    app.add_exception_handler(
        PayloadTooLargeError,
        _fixed_response(status.HTTP_413_CONTENT_TOO_LARGE, "payload too large"),
    )
    app.add_exception_handler(ApprovalConflictError, _approval_conflict)
    app.add_exception_handler(UnprocessableError, _unprocessable)
    app.add_exception_handler(QuotaExceededError, _quota_exceeded)
    app.add_exception_handler(
        WebhookRejectedError, _fixed_response(status.HTTP_400_BAD_REQUEST, "invalid webhook")
    )
    app.add_exception_handler(
        BillingUnavailableError,
        _fixed_response(status.HTTP_503_SERVICE_UNAVAILABLE, "billing is not configured"),
    )
    app.add_exception_handler(
        AuthenticationError,
        _fixed_response(
            status.HTTP_401_UNAUTHORIZED, "not authenticated", {"WWW-Authenticate": "Bearer"}
        ),
    )
    app.add_exception_handler(
        PermissionDeniedError, _fixed_response(status.HTTP_403_FORBIDDEN, "forbidden")
    )
    app.add_exception_handler(
        NotFoundError, _fixed_response(status.HTTP_404_NOT_FOUND, "not found")
    )
    app.add_exception_handler(
        InvalidCursorError,
        _fixed_response(422, "invalid pagination cursor"),
    )
    app.add_exception_handler(
        InvalidInvitationError,
        _fixed_response(status.HTTP_400_BAD_REQUEST, "invalid or expired invitation"),
    )
    app.add_exception_handler(ConflictError, _fixed_response(status.HTTP_409_CONFLICT, "conflict"))
    app.add_exception_handler(
        GenerationUnavailableError,
        _fixed_response(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "workflow generation is unavailable: no LLM provider is configured or reachable",
        ),
    )
    app.add_exception_handler(
        GenerationFailedError,
        _fixed_response(status.HTTP_502_BAD_GATEWAY, "the model did not return a usable proposal"),
    )
    app.add_exception_handler(
        InvalidOAuthStateError,
        _fixed_response(status.HTTP_400_BAD_REQUEST, "invalid or expired authorization"),
    )
    app.add_exception_handler(
        IntegrationNotConfiguredError,
        _fixed_response(status.HTTP_503_SERVICE_UNAVAILABLE, "integration is not configured"),
    )
    app.add_exception_handler(
        ConnectionUnusableError,
        _fixed_response(status.HTTP_409_CONFLICT, "connection must be reconnected"),
    )
    app.add_exception_handler(
        DispatchError,
        _fixed_response(status.HTTP_503_SERVICE_UNAVAILABLE, "execution engine unavailable"),
    )
