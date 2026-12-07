from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse

from app.services.agent_errors import (
    AgentInUseError,
    AgentPublishError,
    DraftConflictError,
    PlaygroundUnavailableError,
    PreconditionRequiredError,
)
from app.services.bundle_format import BundleError
from app.services.errors import (
    ApprovalConflictError,
    AuthenticationError,
    AuthProviderUnavailableError,
    BillingUnavailableError,
    CodedConflictError,
    ConflictError,
    ConnectionUnusableError,
    CredentialsUnreadableError,
    DispatchError,
    EncryptionNotConfiguredError,
    GenerationFailedError,
    GenerationUnavailableError,
    GoogleAppNotConfiguredError,
    InsufficientGrantError,
    IntegrationNotConfiguredError,
    InvalidCursorError,
    InvalidInvitationError,
    InvalidOAuthStateError,
    NotFoundError,
    PayloadTooLargeError,
    PermissionDeniedError,
    QuotaExceededError,
    SeparationOfDutiesError,
    StreamLimitError,
    SuggestionRejectedError,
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


GENERATION_UNAVAILABLE_DETAIL = (
    "workflow generation is unavailable: no LLM provider is configured or reachable"
)


async def _generation_unavailable(request: Request, exc: Exception) -> JSONResponse:
    code = exc.code if isinstance(exc, GenerationUnavailableError) else "PROVIDER_UNAVAILABLE"
    return JSONResponse(
        {"detail": GENERATION_UNAVAILABLE_DETAIL, "code": code},
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
    )


async def _suggestion_rejected(request: Request, exc: Exception) -> JSONResponse:
    # ADR-034: the generator package writes these messages; they never repeat model output.
    return JSONResponse(
        {"detail": f"The suggestion could not be used: {exc}.", "code": "SUGGESTION_INVALID"},
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
    )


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


async def _separation_of_duties(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        {"detail": "forbidden", "code": "separation_of_duties"},
        status_code=status.HTTP_403_FORBIDDEN,
    )


async def _coded_conflict(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, CodedConflictError):
        raise exc
    return JSONResponse(
        {"detail": exc.detail, "code": exc.code}, status_code=status.HTTP_409_CONFLICT
    )


async def _too_many_streams(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        {"detail": str(exc), "code": "too_many_streams"},
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        headers={"Retry-After": "5"},
    )


INSUFFICIENT_GRANT_DETAIL = {
    "insufficient_scope": "the authorization did not include Gmail access: reconnect and "
    "approve every requested permission",
    "missing_refresh_token": "the provider did not grant offline access: reconnect and approve "
    "the request again",
}


async def _insufficient_grant(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, InsufficientGrantError):
        raise exc
    detail = INSUFFICIENT_GRANT_DETAIL.get(exc.code, "the authorization is not sufficient")
    return JSONResponse(
        {"detail": detail, "code": exc.code}, status_code=status.HTTP_400_BAD_REQUEST
    )


async def _credentials_unreadable(request: Request, exc: Exception) -> JSONResponse:
    # Fixed body: never says which key or why.
    return JSONResponse(
        {"detail": "connection must be reconnected", "code": "reconnect_required"},
        status_code=status.HTTP_409_CONFLICT,
    )


async def _draft_conflict(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        {"detail": "Someone else changed this Agent; reload", "code": "draft_conflict"},
        status_code=status.HTTP_409_CONFLICT,
    )


async def _agent_in_use(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        {"detail": "the Agent is in use: archive it instead", "code": "agent_in_use"},
        status_code=status.HTTP_409_CONFLICT,
    )


async def _agent_publish_refused(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, AgentPublishError):
        raise exc
    # Codes and tool names are authored here and by the registry, never prompt content.
    return JSONResponse(
        {"detail": str(exc), "code": exc.code, "tools": exc.tools},
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
    )


async def _bundle_error(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, BundleError):
        raise exc
    # Codes, paths and counts only: an error never echoes Bundle content (ADR-030).
    body: dict[str, object] = {
        "detail": exc.detail,
        "code": exc.code,
        **exc.extra,
        "issues": [i.model_dump(exclude_none=True) for i in exc.issues],
    }
    headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after is not None else None
    return JSONResponse(body, status_code=exc.status_code, headers=headers)


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(BundleError, _bundle_error)
    app.add_exception_handler(DraftConflictError, _draft_conflict)
    app.add_exception_handler(AgentInUseError, _agent_in_use)
    app.add_exception_handler(
        PlaygroundUnavailableError,
        _fixed_response(
            status.HTTP_503_SERVICE_UNAVAILABLE, "the Playground is unavailable: no LLM provider"
        ),
    )
    app.add_exception_handler(AgentPublishError, _agent_publish_refused)
    app.add_exception_handler(
        PreconditionRequiredError,
        _fixed_response(status.HTTP_428_PRECONDITION_REQUIRED, "If-Match header is required"),
    )
    app.add_exception_handler(
        EncryptionNotConfiguredError,
        _fixed_response(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "AGENTFLOW_ENCRYPTION_KEYS is not set: API keys cannot be stored. Run `make env` "
            "(it generates one) or set it in .env, then restart the API.",
        ),
    )
    app.add_exception_handler(StreamLimitError, _too_many_streams)
    app.add_exception_handler(
        PayloadTooLargeError,
        _fixed_response(status.HTTP_413_CONTENT_TOO_LARGE, "payload too large"),
    )
    app.add_exception_handler(CredentialsUnreadableError, _credentials_unreadable)
    app.add_exception_handler(InsufficientGrantError, _insufficient_grant)
    app.add_exception_handler(ApprovalConflictError, _approval_conflict)
    app.add_exception_handler(CodedConflictError, _coded_conflict)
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
        AuthProviderUnavailableError,
        _fixed_response(status.HTTP_503_SERVICE_UNAVAILABLE, "authentication is not available"),
    )
    app.add_exception_handler(
        PermissionDeniedError, _fixed_response(status.HTTP_403_FORBIDDEN, "forbidden")
    )
    app.add_exception_handler(SeparationOfDutiesError, _separation_of_duties)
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
    app.add_exception_handler(GenerationUnavailableError, _generation_unavailable)
    app.add_exception_handler(SuggestionRejectedError, _suggestion_rejected)
    app.add_exception_handler(
        GenerationFailedError,
        _fixed_response(status.HTTP_502_BAD_GATEWAY, "the model did not return a usable proposal"),
    )
    app.add_exception_handler(
        InvalidOAuthStateError,
        _fixed_response(status.HTTP_400_BAD_REQUEST, "invalid or expired authorization"),
    )
    app.add_exception_handler(
        GoogleAppNotConfiguredError,
        _fixed_response(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "the Google app is not configured; ask an Admin to set it up in Settings",
        ),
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
