class AuthenticationError(Exception):
    """The caller is not (or is no longer) authenticated: maps to HTTP 401."""


class AuthProviderUnavailableError(RuntimeError):
    """No usable identity provider (e.g. the dev provider outside dev/test): HTTP 503 on login,
    and a startup error. Never raised for requests that merely carry an access token."""


class PermissionDeniedError(Exception):
    """The caller is authenticated but their role does not allow the action: HTTP 403."""


class SeparationOfDutiesError(PermissionDeniedError):
    """The requester of an approval may not decide it while someone else could: HTTP 403 with
    ``code: separation_of_duties`` so a client can say why."""


class NotFoundError(Exception):
    """The resource does not exist, or is not visible to the caller: HTTP 404."""


class InvalidCursorError(Exception):
    """A pagination cursor that this server did not issue: HTTP 422."""


class InvalidInvitationError(Exception):
    """Unknown, used, revoked, expired or foreign invitation token: HTTP 400."""


class ConflictError(Exception):
    """The request conflicts with current state, e.g. removing the last owner: HTTP 409."""


class CodedConflictError(ConflictError):
    """A conflict the user can act on: HTTP 409 with a fixed, service-authored ``detail`` and a
    ``code``. Never carries request content."""

    code = "conflict"
    detail = "conflict"

    def __init__(self) -> None:
        super().__init__(self.detail)


class LastOwnerError(CodedConflictError):
    """Demoting or removing the only Owner of an organization."""

    code = "last_owner"
    detail = "an organization must keep at least one owner"


class AlreadyMemberError(CodedConflictError):
    """Inviting an address that already belongs to a member."""

    code = "already_member"
    detail = "already a member"


class ApprovalConflictError(ConflictError):
    """A decision on an approval request that can no longer be taken: HTTP 409 with a ``code``
    (``approval_already_decided`` or ``approval_expired``). Never carries request content."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class GenerationUnavailableError(Exception):
    """No LLM provider is configured or reachable: HTTP 503 with ``code``
    ``PROVIDER_NOT_CONFIGURED`` or ``PROVIDER_UNAVAILABLE``."""

    def __init__(self, message: str, code: str = "PROVIDER_NOT_CONFIGURED") -> None:
        super().__init__(message)
        self.code = code


class SuggestionRejectedError(Exception):
    """ADR-034 field fill: the request or the model's suggestion is not a valid config: HTTP 422.
    The message is written by the generator package, never model output or user text."""


class GenerationFailedError(Exception):
    """The model's answer could not be turned into a proposal: HTTP 502."""


class InvalidOAuthStateError(Exception):
    """Unknown, used, expired or foreign OAuth state, or a failed code exchange: HTTP 400."""


class InsufficientGrantError(Exception):
    """The provider's consent did not include what we need: HTTP 400 with a ``code``
    (``insufficient_scope`` or ``missing_refresh_token``). The user must reconnect."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class IntegrationNotConfiguredError(Exception):
    """The provider or encryption key is not configured on this server: HTTP 503."""


class GoogleAppNotConfiguredError(IntegrationNotConfiguredError):
    """No Google OAuth app is configured for the organization (or the server): HTTP 503 with a
    message that tells the person to ask an Admin (ADR-033)."""


class ConnectionUnusableError(Exception):
    """The connection is expired or revoked and must be reconnected: HTTP 409."""


class CredentialsUnreadableError(ConnectionUnusableError):
    """The stored credentials cannot be decrypted (their encryption key was removed or changed):
    HTTP 409 ``reconnect_required``. The connection row is left as it is."""


class DispatchError(Exception):
    """The execution engine (Temporal) could not be reached or refused the request: HTTP 503."""


class UnprocessableError(Exception):
    """The request is well formed but cannot be accepted (bad cron, invalid workflow): HTTP 422."""


class QuotaExceededError(Exception):
    """The organization's plan does not allow another unit of ``resource`` (ADR-017).

    HTTP 402 for plan limits (executions, tokens, integrations: upgrade or wait for the next
    period) and 429 for ``concurrent_executions`` (a run finishing frees a slot).
    """

    def __init__(self, resource: str, limit: int, used: int, plan: str) -> None:
        super().__init__(f"plan limit reached: {resource}")
        self.resource = resource
        self.limit = limit
        self.used = used
        self.plan = plan


class PayloadTooLargeError(Exception):
    """The request body exceeds the endpoint's cap: HTTP 413 (never read past the cap)."""


class StreamLimitError(Exception):
    """Too many concurrent event streams for this user or organization: HTTP 429."""

    def __init__(self, scope: str) -> None:
        super().__init__(f"too many concurrent streams for this {scope}")


class WebhookRejectedError(Exception):
    """A billing webhook failed signature, freshness or payload validation: HTTP 400."""


class BillingUnavailableError(Exception):
    """Billing is not configured on this server (e.g. no webhook secret): HTTP 503."""


class EncryptionNotConfiguredError(Exception):
    """A secret cannot be stored because AGENTFLOW_ENCRYPTION_KEYS is not (validly) set:
    HTTP 503 with a fixed, actionable message. Never carries the secret."""
