"""Errors raised by the tool registry. Messages never contain secrets or raw argument values."""

from typing import Literal

Outcome = Literal["succeeded", "denied", "failed", "timed_out", "replayed"]


class ToolError(Exception):
    """Base class. ``outcome`` is what the audit trail records for the failed invocation."""

    outcome: Outcome = "failed"
    retryable: bool = False


class RegistryError(ToolError):
    """The registry was misused by (trusted) application code."""


class DuplicateToolError(RegistryError):
    pass


class InvalidToolNameError(RegistryError):
    pass


class RegistryLockedError(RegistryError):
    """Tools can only be registered during trusted startup, before the registry is sealed."""


class UnknownToolError(ToolError):
    outcome = "denied"


class ToolPermissionError(ToolError):
    """The organization or the execution is not allowed to use this tool."""

    outcome = "denied"


class ApprovalRequiredError(ToolPermissionError):
    """A sensitive side effect needs an approval grant (ADR-014) that was not supplied."""


class ApprovalArgumentsTooLargeError(ToolPermissionError):
    """The arguments are too large for a person to review in full, so no approval is requested."""


class PrivateDataEgressBlocked(ToolPermissionError):  # noqa: N818 (ADR-031 name)
    """ADR-031: private data would reach an Egress Tool. The message never repeats the data."""


class ToolInputError(ToolError):
    pass


class ToolOutputError(ToolError):
    pass


class ToolTimeoutError(ToolError):
    outcome = "timed_out"
    retryable = True


class ToolExecutionError(ToolError):
    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


class ConnectionUnavailableError(ToolError):
    """The connection is missing, belongs to another organization, or is unusable."""

    outcome = "denied"


class IdempotencyConflictError(ToolError):
    """The idempotency key was already used with different arguments."""
