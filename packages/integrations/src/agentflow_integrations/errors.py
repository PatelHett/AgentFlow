"""Normalized integration errors.

Provider-specific failures are mapped onto a small closed set of codes, so callers (the API, the
worker, later the tool registry) never depend on Google-specific shapes. Messages are fixed text
or short provider error codes: they never contain tokens, authorization codes or response bodies.
"""

from enum import StrEnum


class ErrorCode(StrEnum):
    AUTH_EXPIRED = "auth_expired"  # token rejected or refresh impossible: reconnect needed
    PERMISSION_DENIED = "permission_denied"  # scope or resource access refused
    NOT_FOUND = "not_found"
    RATE_LIMITED = "rate_limited"
    INVALID_REQUEST = "invalid_request"
    INSUFFICIENT_SCOPE = "insufficient_scope"  # consent did not include the scopes we need
    MISSING_REFRESH_TOKEN = "missing_refresh_token"  # noqa: S105 - an error code, not a secret
    UNAVAILABLE = "unavailable"  # provider outage, timeout or transport failure (retryable)
    UNKNOWN = "unknown"


class IntegrationError(Exception):
    """Base class for every error this package raises."""


class ConnectorError(IntegrationError):
    """A provider call failed; `code` is the normalized reason."""

    def __init__(self, code: ErrorCode, message: str | None = None) -> None:
        super().__init__(message or code.value)
        self.code = code

    @property
    def retryable(self) -> bool:
        return self.code in {ErrorCode.UNAVAILABLE, ErrorCode.RATE_LIMITED}


class CredentialError(IntegrationError):
    """Credentials cannot be sealed, unsealed or configured. Never carries secret material."""
