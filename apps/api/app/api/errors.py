from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse

from app.services.errors import (
    AuthenticationError,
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
    UnprocessableError,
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


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(UnprocessableError, _unprocessable)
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
