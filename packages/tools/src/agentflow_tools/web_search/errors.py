"""Normalized Search Provider errors (ADR-021). Messages never contain the query text."""

from agentflow_tools.errors import ToolError


class SearchTimeout(ToolError):
    outcome = "timed_out"
    retryable = True


class SearchEngineBlocked(ToolError):
    """An upstream engine refused or rate-limited the instance, and none returned results."""


class SearchProviderUnavailable(ToolError):
    retryable = True


class SearchProviderError(ToolError):
    """The provider answered with something that is not a valid response."""


class SearchLimitExceeded(ToolError):
    """The Execution used its searches (cache hits included)."""
