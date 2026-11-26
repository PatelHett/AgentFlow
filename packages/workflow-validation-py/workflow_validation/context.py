"""Explicit validation context: everything the engine may know besides the workflow itself.

The caller (API, worker, tests) builds this from its own data; the engine never reads a
database, the network or the environment, so validation stays pure and deterministic.
"""

from typing import Any

from pydantic import BaseModel, ConfigDict


class IntegrationConnection(BaseModel):
    """A credential/connection available to the workflow's owner and the permissions granted."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    provider: str
    permissions: frozenset[str] = frozenset()


class ToolInfo(BaseModel):
    """A registered tool (ADR-012) as the validator needs to know it. Built by the caller from the
    tool registry and the organization's tool grants; the engine never imports the registry."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    description: str = ""
    input_schema: dict[str, Any]  # JSON Schema of the tool's arguments
    granted: bool = True  # whether the organization has enabled the tool
    connection_providers: tuple[str, ...] = ()  # non-empty: needs a connection of one of these
    private_data: bool = False  # ADR-031: output is Private Data (mailbox, memory)
    egress: bool = False  # ADR-031: input leaves the platform (web, http, send)


class AgentVersionInfo(BaseModel):
    """An Agent Version (ADR-020) the caller found for a reference. ``visible`` is False when it
    exists but belongs to another organization. Built by the caller; the engine never looks up."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    visible: bool = True
    # ADR-027: what the Evaluator rules need to know about a version (the caller reads them from
    # the stored configuration and the tool registry; the defaults are the harmless values)
    agent_id: str | None = None
    archived: bool = False  # the Agent is archived: no new references
    delegation_depth: int = 0
    delegates: tuple[str, ...] = ()
    sensitive_tools: tuple[str, ...] = ()  # of its allowed tools
    structured_output: bool = True  # the model supports structured output (ADR-023)
    max_tokens: int | None = None  # its Step token budget


class ValidationContext(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    connections: tuple[IntegrationConnection, ...] = ()
    tools: tuple[ToolInfo, ...] = ()
    # Node types that require a connection, mapped to the providers it may come from. Types
    # absent here need no connection (a connection_id given on them is still checked).
    node_connection_providers: dict[str, tuple[str, ...]] = {}
    # ADR-019: the Agent Versions the `agent.run` nodes may name. ``None`` means the caller cannot
    # look them up (before ADR-020 exists), so the existence rules are skipped.
    agent_versions: tuple[AgentVersionInfo, ...] | None = None
