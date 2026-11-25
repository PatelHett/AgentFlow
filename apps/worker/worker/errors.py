from agentflow_execution import ErrorType


class ExecutionNotFoundError(Exception):
    """The execution row the workflow was started for does not exist (non-retryable)."""


class NodeExecutionError(Exception):
    """A node handler failed. ``retryable`` tells Temporal whether another attempt can help."""

    def __init__(self, error_type: ErrorType, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.error_type = error_type
        self.retryable = retryable


class ScheduleTargetError(Exception):
    """The workflow or version a schedule points at does not exist (it can never run)."""
