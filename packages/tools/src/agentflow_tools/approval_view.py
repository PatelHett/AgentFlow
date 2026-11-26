"""What a person is shown when asked to approve a tool call (ADR-014).

The approval grant binds the digest of the FULL arguments, so the approver must see the full
arguments: credentials are redacted but nothing is truncated. Arguments too large to be reviewed
in full are refused outright (fail closed) instead of being approved from a prefix.
"""

import json
from dataclasses import dataclass
from typing import Any

from agentflow_tools.errors import ApprovalArgumentsTooLargeError
from agentflow_tools.memory import approval_display_arguments
from agentflow_tools.redaction import redact
from agentflow_tools.runner import arguments_digest

MAX_APPROVAL_ARGUMENT_BYTES = 65_536


@dataclass(frozen=True)
class ApprovalArguments:
    shown: dict[str, Any]  # credentials redacted, never truncated
    digest: str  # of the full, unredacted arguments: what the grant binds
    size_bytes: int


def approval_arguments(tool: str, arguments: dict[str, Any]) -> ApprovalArguments:
    size = len(json.dumps(arguments, sort_keys=True, default=str).encode())
    if size > MAX_APPROVAL_ARGUMENT_BYTES:
        raise ApprovalArgumentsTooLargeError(
            f"the arguments of {tool} are {size} bytes: too large to be approved "
            f"(limit {MAX_APPROVAL_ARGUMENT_BYTES} bytes); reduce the content"
        )
    return ApprovalArguments(
        shown=redact(
            approval_display_arguments(arguments) if tool.startswith("memory.") else arguments,
            complete=True,
        ),
        digest=arguments_digest(tool, arguments),
        size_bytes=size,
    )
