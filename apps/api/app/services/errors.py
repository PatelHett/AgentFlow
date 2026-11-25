class AuthenticationError(Exception):
    """The caller is not (or is no longer) authenticated: maps to HTTP 401."""


class PermissionDeniedError(Exception):
    """The caller is authenticated but their role does not allow the action: HTTP 403."""


class NotFoundError(Exception):
    """The resource does not exist, or is not visible to the caller: HTTP 404."""


class InvalidInvitationError(Exception):
    """Unknown, used, revoked, expired or foreign invitation token: HTTP 400."""


class ConflictError(Exception):
    """The request conflicts with current state, e.g. removing the last owner: HTTP 409."""


class DispatchError(Exception):
    """The execution engine (Temporal) could not be reached or refused the request: HTTP 503."""
