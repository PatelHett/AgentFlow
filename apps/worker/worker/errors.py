from typing import Any

from agentflow_execution import ErrorType


class ExecutionNotFoundError(Exception):
    """The execution row the workflow was started for does not exist (non-retryable)."""


class NodeExecutionError(Exception):
    """A node handler failed. ``retryable`` tells Temporal whether another attempt can help."""

    def __init__(
        self,
        error_type: ErrorType,
        message: str,
        *,
        retryable: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.error_type = error_type
        self.retryable = retryable
        # What the failed attempt already consumed (LLM usage): recorded on the failed step so
        # failed and retried attempts still count toward token and cost totals (ADR-016).
        self.details = details


class ScheduleTargetError(Exception):
    """The workflow or version a schedule points at does not exist (it can never run)."""


class TransientError(Exception):
    """A handler failure that another attempt can fix (rate limit, upstream blip). Raise this, or
    a builtin ``OSError`` (connection and timeout errors), to be retried; any other unclassified
    exception is treated as a bug and fails the node without retrying."""
