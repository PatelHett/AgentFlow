"""Human approval (ADR-014): the messages and the signal a node raises when it needs a person.

A node never waits itself. Its handler raises ``ApprovalNeededError``; the ``execute_node``
activity turns that into ``NodeOutcome.approval``; the (deterministic) workflow then creates the
request, waits for the signal or the expiry timer, reads the decision back from the database and
either runs the node again with the approved request id or fails the execution.
"""

import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from agentflow_execution import ApprovalStatus


class _Message(BaseModel):
    model_config = ConfigDict(frozen=True)


class ApprovalNeeded(_Message):
    """What the person is asked to approve. ``kind`` is ``gate`` for an explicit
    ``approval.human`` node and ``tool_call`` for a sensitive Tool call (ADR-012), in which case
    the request is bound to the tool and a digest of the exact arguments."""

    kind: Literal["gate", "tool_call"]
    prompt: str | None = None
    tool: str | None = None
    arguments: dict[str, Any] | None = None  # complete, credentials redacted; never truncated
    arguments_digest: str | None = None
    arguments_size_bytes: int | None = None  # of the full arguments the digest covers
    context: dict[str, Any] = Field(default_factory=dict)  # untrusted upstream data
    delegation_chain: list[str] = Field(default_factory=list)  # ADR-025: root Agent > ... > caller


class ApprovalNeededError(Exception):
    """Raised by a node handler: this step cannot run until a person approves it."""

    def __init__(self, needed: ApprovalNeeded) -> None:
        super().__init__("approval required")
        self.needed = needed


class RequestApprovalInput(_Message):
    organization_id: uuid.UUID
    execution_id: uuid.UUID
    node_id: str
    needed: ApprovalNeeded


class ApprovalTicket(_Message):
    request_id: uuid.UUID
    expires_in_seconds: float


class SettleApprovalInput(_Message):
    organization_id: uuid.UUID
    execution_id: uuid.UUID
    request_id: uuid.UUID
    expire: bool = False  # the workflow's expiry timer fired: record it if still pending


class ApprovalSettlement(_Message):
    status: ApprovalStatus
    decided_by_id: uuid.UUID | None = None
    comment: str | None = None
