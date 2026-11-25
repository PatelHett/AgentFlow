class AuthenticationError(Exception):
    """The caller is not (or is no longer) authenticated: maps to HTTP 401."""


class PermissionDeniedError(Exception):
    """The caller is authenticated but their role does not allow the action: HTTP 403."""


class NotFoundError(Exception):
    """The resource does not exist, or is not visible to the caller: HTTP 404."""


class InvalidCursorError(Exception):
    """A pagination cursor that this server did not issue: HTTP 422."""


class InvalidInvitationError(Exception):
    """Unknown, used, revoked, expired or foreign invitation token: HTTP 400."""


class ConflictError(Exception):
    """The request conflicts with current state, e.g. removing the last owner: HTTP 409."""


class GenerationUnavailableError(Exception):
    """No LLM provider is configured or reachable: HTTP 503."""


class GenerationFailedError(Exception):
    """The model's answer could not be turned into a proposal: HTTP 502."""


class InvalidOAuthStateError(Exception):
    """Unknown, used, expired or foreign OAuth state, or a failed code exchange: HTTP 400."""


class IntegrationNotConfiguredError(Exception):
    """The provider or encryption key is not configured on this server: HTTP 503."""


class ConnectionUnusableError(Exception):
    """The connection is expired or revoked and must be reconnected: HTTP 409."""


class DispatchError(Exception):
    """The execution engine (Temporal) could not be reached or refused the request: HTTP 503."""


class UnprocessableError(Exception):
    """The request is well formed but cannot be accepted (bad cron, invalid workflow): HTTP 422."""
