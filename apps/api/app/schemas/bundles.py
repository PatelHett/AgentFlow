"""The Bundle (ADR-030): one JSON document holding a Workflow definition, the Agent Versions it
uses (configuration only), the names of the Tools it needs and an integrity hash.

Every model rejects unknown fields, so an organization id, a Connection id or a user id cannot hide
in a Bundle. ``agent.run`` Nodes name their Agent by the bundle-local ``agent_key`` (the
``agent_version_id`` of the database is never in a Bundle).
"""

import datetime as dt
import uuid
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

BUNDLE_SCHEMA_VERSION = "1.0"
AGENT_KEY_PATTERN = r"^[a-z][a-z0-9_-]{0,63}$"
MAX_SYSTEM_PROMPT_CHARS = 32 * 1024


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BundleAgentLimits(_Strict):
    max_tool_calls: int = Field(default=5, ge=0, le=25)
    max_retries: int = Field(default=2, ge=0, le=5)
    timeout_seconds: int = Field(default=120, ge=1, le=600)
    delegation_depth: int = Field(default=1, ge=0, le=2)
    token_budget: int = Field(default=50_000, ge=1, le=1_000_000)  # ADR-025
    max_tokens: int | None = Field(default=None, ge=1, le=5_000_000)  # ADR-027


class BundleAgentConfig(_Strict):
    system_prompt: Annotated[str, StringConstraints(min_length=1)]
    provider: Annotated[str, StringConstraints(min_length=1, max_length=50)]
    model: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    temperature: float = Field(ge=0.0, le=2.0)
    tools: list[str]
    limits: BundleAgentLimits
    execution_mode: Literal["approval", "autonomous"]


class BundleAgent(_Strict):
    key: Annotated[str, StringConstraints(pattern=AGENT_KEY_PATTERN)]
    name: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    description: Annotated[str, StringConstraints(max_length=2000)] = ""
    config: BundleAgentConfig


class BundleWorkflow(_Strict):
    name: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    description: Annotated[str, StringConstraints(max_length=2000)] = ""
    # An ADR-005 WorkflowGraph in bundle form; validated in the semantic step, not here.
    definition: dict[str, Any]


class BundleIntegrity(_Strict):
    algorithm: Literal["sha256"]
    hash: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class Bundle(_Strict):
    bundle_schema_version: str
    workflow: BundleWorkflow
    agents: list[BundleAgent]
    tools: list[str]
    integrity: BundleIntegrity


# -- API responses -------------------------------------------------------------------------------


class BundleIssue(BaseModel):
    """A finding about a Bundle. ``code`` is an ADR-007 issue code or a bundle-level code
    (``BUNDLE_TOOLS_MISMATCH``, ``CONNECTION_REFERENCE_REMOVED``, ``UNKNOWN_AGENT_KEY``,
    ``UNKNOWN_TOOL`` for an Agent's Tool list). Messages never contain Bundle prose."""

    code: str
    severity: Literal["error", "warning"]
    message: str
    node_id: str | None = None
    agent_key: str | None = None
    suggested_resolution: str


class ImportedAgent(BaseModel):
    key: str
    agent_id: uuid.UUID
    name: str
    status: Literal["draft", "published"]
    imported_unreviewed: bool


class UnboundConnection(BaseModel):
    node_id: str
    label: str
    needs: str  # the Tool or Node type that needs a Connection


class ImportResponse(BaseModel):
    import_id: uuid.UUID
    workflow_id: uuid.UUID
    workflow_name: str
    status: Literal["awaiting_agents", "finished"]
    bundle_hash: str
    agents: list[ImportedAgent]
    warnings: list[BundleIssue]
    unbound_connections: list[UnboundConnection]
    tools_not_granted: list[str]


class FinishResponse(BaseModel):
    import_id: uuid.UUID
    workflow_id: uuid.UUID
    version_number: int
    warnings: list[BundleIssue]
    unbound_connections: list[UnboundConnection]
    tools_not_granted: list[str]


class ImportStatusResponse(BaseModel):
    import_id: uuid.UUID
    workflow_id: uuid.UUID
    status: Literal["awaiting_agents", "finished"]
    agents: list[ImportedAgent]
    created_at: dt.datetime


# -- Templates (ADR-029) -------------------------------------------------------------------------


class TemplateRequires(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tools: list[str] = Field(default_factory=list)
    connections: list[str] = Field(default_factory=list)


class TemplateMeta(BaseModel):
    """The envelope's ``template`` member of a built-in Template file."""

    model_config = ConfigDict(extra="forbid")

    slug: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,63}$")]
    template_version: int = Field(ge=1)
    title: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    description: Annotated[str, StringConstraints(max_length=2000)] = ""
    requires: TemplateRequires = Field(default_factory=TemplateRequires)
    needs_adrs: list[int] = Field(default_factory=list)


class TemplateSummary(BaseModel):
    kind: Literal["built-in", "organization"]
    id: str  # the slug of a built-in Template, the row id of an organization Template
    title: str
    description: str
    template_version: int | None = None
    requires: TemplateRequires
    published: bool = True
    created_at: dt.datetime | None = None


class TemplateList(BaseModel):
    builtin: list[TemplateSummary]
    organization: list[TemplateSummary]


class TemplateCreate(BaseModel):
    workflow_id: uuid.UUID
    version_number: int | None = Field(default=None, ge=1)
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)


class CloneRequest(BaseModel):
    project_id: uuid.UUID
    template_version: int | None = Field(default=None, ge=1)  # built-in Templates only


class CloneReportItem(BaseModel):
    kind: Literal["tool_not_granted", "connection_unbound"]
    name: str  # the Tool, or the Node id for an unbound Connection
    message: str


class RequiredTool(BaseModel):
    name: str
    registered: bool
    granted: bool


class CloneReport(BaseModel):
    workflow_id: uuid.UUID
    workflow_name: str
    version_number: int
    origin: dict[str, Any]
    required_tools: list[RequiredTool]
    items: list[CloneReportItem]
    warnings: list[BundleIssue]
