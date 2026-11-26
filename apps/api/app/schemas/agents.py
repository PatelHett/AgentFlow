import datetime as dt
import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from agentflow_tools.agent_config import AgentSettings


class PublishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    change_note: str | None = Field(default=None, max_length=500)
    # ADR-030: an imported Agent is published only with this explicit confirmation
    confirm_prompt_reviewed: bool = False


class AgentResponse(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    status: str  # active | archived
    revision: int  # send it back as If-Match when saving the Draft
    draft: AgentSettings
    latest_version: int | None
    created_at: dt.datetime
    updated_at: dt.datetime
    imported_unreviewed: bool = False  # ADR-030: "imported, review before running"
    source: str | None = None  # ADR-029/030: built-in, template:<id> or import


class AgentVersionResponse(BaseModel):
    id: uuid.UUID
    agent_id: uuid.UUID
    version: int
    config: AgentSettings
    published_by_id: uuid.UUID | None
    change_note: str | None
    created_at: dt.datetime
    # unified-style diff of the system prompt against the previous version (None for version 1)
    prompt_diff: str | None = None
    # ADR-025 publish-time warnings (e.g. ``DELEGATE_TOOL_NOT_GRANTED: <agent> uses <tool>``)
    warnings: list[str] = Field(default_factory=list)


class PlaygroundRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input: str = Field(min_length=1, max_length=20_000)


class WouldHaveCalled(BaseModel):
    tool: str
    arguments: dict[str, Any]


class PlaygroundToolCall(BaseModel):
    tool: str
    outcome: str
    executed: bool


class PlaygroundResponse(BaseModel):
    execution_id: uuid.UUID
    status: str  # COMPLETED | FAILED
    output: dict[str, Any] | None
    error: str | None
    error_type: str | None = None
    tool_calls: list[PlaygroundToolCall]
    would_have_called: list[WouldHaveCalled]
    settings_snapshot: dict[str, Any]
