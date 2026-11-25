"""Contract between the API (a Temporal *client*) and the worker (workflows and activities).

Both sides import this package instead of each other: workflow name, workflow-id derivation,
message shapes, error types and the client helpers that start, cancel and signal an execution.
"""

from agentflow_execution.client import (
    StartOutcome,
    cancel_execution,
    connect,
    signal_execution,
    start_execution,
)
from agentflow_execution.contract import (
    DEFAULT_TASK_QUEUE,
    SIGNAL_NAME,
    STATUS_QUERY_NAME,
    TERMINAL_STATUSES,
    WORKFLOW_NAME,
    ErrorType,
    ExecutionRequest,
    ExecutionResult,
    ExecutionStatus,
    SignalMessage,
    new_trace_id,
    valid_trace_id,
    workflow_id_for,
)
from agentflow_execution.redaction import REDACTED, redact, redact_text

__all__ = [
    "REDACTED",
    "DEFAULT_TASK_QUEUE",
    "SIGNAL_NAME",
    "STATUS_QUERY_NAME",
    "TERMINAL_STATUSES",
    "WORKFLOW_NAME",
    "ErrorType",
    "ExecutionRequest",
    "ExecutionResult",
    "ExecutionStatus",
    "SignalMessage",
    "StartOutcome",
    "cancel_execution",
    "new_trace_id",
    "redact",
    "redact_text",
    "valid_trace_id",
    "connect",
    "signal_execution",
    "start_execution",
    "workflow_id_for",
]
