"""Normalized Search Provider errors (ADR-021). Messages never contain the query text."""

from agentflow_tools.errors import ToolError


class SearchTimeout(ToolError):  # noqa: N818 - names fixed by ADR-021
    outcome = "timed_out"
    retryable = True


class SearchEngineBlocked(ToolError):  # noqa: N818 - names fixed by ADR-021
    """An upstream engine refused or rate-limited the instance, and none returned results."""


class SearchProviderUnavailable(ToolError):  # noqa: N818 - names fixed by ADR-021
    retryable = True


class SearchProviderError(ToolError):
    """The provider answered with something that is not a valid response."""


class SearchLimitExceeded(ToolError):  # noqa: N818 - names fixed by ADR-021
    """The Execution used its searches (cache hits included)."""
