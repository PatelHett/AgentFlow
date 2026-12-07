import datetime as dt
import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field


class DecisionBody(BaseModel):
    comment: str | None = Field(default=None, max_length=1000)


class ApprovalResponse(BaseModel):
    """An approval request, shown as data.

    ``requested_action`` and ``context`` can contain text written by outsiders (an email body, a
    model's output, tool arguments). They are returned as JSON values only, never interpolated
    into a title or message, after secrets were redacted; ``untrusted_fields`` lists them so a
    client renders them as plain text (never as HTML, markup or instructions).
    """

    id: uuid.UUID
    execution_id: uuid.UUID
    node_id: str
    status: Literal["pending", "approved", "rejected", "expired"]  # expired also once past due
    kind: str  # "gate" (an approval.human node) or "tool_call" (a sensitive Tool call)
    tool: str | None
    requested_action: dict[str, Any]
    context: dict[str, Any] | None
    content_trust: Literal["untrusted"] = "untrusted"
    untrusted_fields: list[str]
    expires_at: dt.datetime
    created_at: dt.datetime
    requested_by_id: uuid.UUID | None
    decided_by_id: uuid.UUID | None
    decided_at: dt.datetime | None
    decision_comment: str | None
    used: bool  # an approved Tool grant that was already spent
    # where it came from, for the Approvals inbox (None for a Playground run or a missing node)
    workflow_id: uuid.UUID | None = None
    workflow_name: str | None = None
    node_label: str | None = None


class ApprovalPage(BaseModel):
    items: list[ApprovalResponse]
    next_cursor: str | None


class ApprovalSettingsResponse(BaseModel):
    owners_may_self_approve: bool


class ApprovalSettingsUpdate(BaseModel):
    owners_may_self_approve: bool
