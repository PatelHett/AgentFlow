"""Typed errors of the Agent lifecycle (ADR-020); the API maps them to fixed HTTP bodies."""


class DraftConflictError(Exception):
    """The Draft changed since the caller read it (stale ``If-Match`` revision): HTTP 409
    ``draft_conflict``. Nothing was written."""


class PreconditionRequiredError(Exception):
    """A Draft save without an ``If-Match`` revision: HTTP 428."""


class AgentInUseError(Exception):
    """The Agent is referenced by a Workflow Version (or has published versions): HTTP 409
    ``agent_in_use``. Archive it instead."""


class AgentPublishError(Exception):
    """Publish refused, no version created: HTTP 422 with a ``code`` (``TOOL_NOT_GRANTED``,
    ``SENSITIVE_TOOL_IN_AUTONOMOUS_MODE``, ...) and the offending tool names."""

    def __init__(self, code: str, message: str, tools: list[str] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.tools = tools or []


class PlaygroundUnavailableError(Exception):
    """No LLM provider is configured on this server: HTTP 503."""
