"""Tool metadata: what a tool is, what it accepts and returns, and what it may do."""

import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel

from agentflow_integrations import Connector, TokenSet

ConnectionKind = Literal["mail", "calendar"]

# Providers (ADR-013 connectors) that satisfy each kind of connection a tool can need.
PROVIDERS_BY_KIND: dict[str, tuple[str, ...]] = {
    "mail": ("gmail", "mock"),
    "calendar": ("mock_calendar",),
}

TOOL_NAME = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")


@dataclass(frozen=True)
class ResolvedConnection:
    """An organization's connection, resolved by trusted code. Credentials never leave here."""

    connection_id: str
    provider: str
    connector: Connector = field(repr=False)
    tokens: TokenSet = field(repr=False)


@dataclass
class ToolUsage:
    """Language-model usage of ONE tool call, reported by handlers that call a model so that the
    step's usage (ADR-016) and the organization's quotas (ADR-017) include it."""

    llm_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    estimated_cost_usd: Decimal | None = Decimal(0)  # None once any call had an unknown price
    correlation_ids: list[str] = field(default_factory=list)

    def add(
        self,
        prompt_tokens: int,
        completion_tokens: int,
        cost: Decimal | None,
        correlation_id: str | None = None,
    ) -> None:
        self.llm_calls += 1
        self.prompt_tokens += prompt_tokens
        self.completion_tokens += completion_tokens
        self.estimated_cost_usd = (
            None
            if self.estimated_cost_usd is None or cost is None
            else self.estimated_cost_usd + cost
        )
        if correlation_id:
            self.correlation_ids.append(correlation_id)


@dataclass(frozen=True)
class ToolContext:
    """What a handler may use besides its validated input."""

    organization_id: uuid.UUID
    execution_id: uuid.UUID | None
    connection: ResolvedConnection | None = None
    usage: ToolUsage = field(default_factory=ToolUsage)  # a handler that calls a model adds here
    # Facts a handler reports for the audit record of this call (never secrets or raw content).
    audit_details: dict[str, Any] = field(default_factory=dict)
    # Who and what, set by trusted code from the call's identity (never from model output): the
    # Step (node), the Agent Version, and the ADR-031 source labels of the content that entered
    # the Agent's context in this Step. ADR-026 memory provenance reads them.
    node_id: str | None = None
    agent_version_id: str | None = None
    source_labels: tuple[str, ...] = ()


ToolHandler = Callable[[ToolContext, Any], Awaitable[BaseModel]]
ApprovalPredicate = Callable[[Any], bool]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    handler: ToolHandler
    timeout_seconds: float = 10.0
    requires_approval: bool = False  # a sensitive side effect: refused without an approval grant
    approval_predicate: ApprovalPredicate | None = None  # needs approval only for some inputs
    idempotent: bool = False  # accepts an idempotency key: repeated calls repeat no side effect
    connection_kind: ConnectionKind | None = None  # needs a connection of this kind
    side_effects: Literal["none", "read", "write"] = "none"
    # ADR-031 labels. private_data: the output is Private Data (mailbox, memory). egress: the input
    # leaves the platform (web, http, send). Both default to False so existing tools are unchanged;
    # every new Tool that sends data out MUST declare egress=True.
    private_data: bool = False
    egress: bool = False
    # The arguments as the audit trail records them (before redaction), for a tool whose input
    # carries content the audit must not keep (ADR-026 memory values: size and hash only).
    audit_arguments: Callable[[dict[str, Any]], dict[str, Any]] | None = None

    @property
    def sensitive(self) -> bool:
        """The product term Sensitive Tool (ADR-020): it sends, writes or deletes. Declared in
        trusted code by ``requires_approval`` or a per-input ``approval_predicate``."""
        return self.requires_approval or self.approval_predicate is not None

    def needs_approval(self, data: BaseModel) -> bool:
        if self.approval_predicate is not None:
            return self.approval_predicate(data)
        return self.requires_approval


def narrow[M: BaseModel](data: object, model: type[M]) -> M:
    """The validated input is an instance of the tool's input model; make the type checker know."""
    if not isinstance(data, model):
        raise TypeError(f"expected {model.__name__}")
    return data


@dataclass(frozen=True)
class ToolDescriptor:
    """The public, serializable description of a tool (workflow validation, generator, API)."""

    name: str
    description: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    timeout_seconds: float
    requires_approval: bool
    idempotent: bool
    connection_kind: str | None
    connection_providers: tuple[str, ...]  # providers that satisfy connection_kind
    side_effects: str
    private_data: bool = False
    egress: bool = False
    content_trust: str = "untrusted"  # every Tool output is Untrusted Content (ADR-031)
    sensitive: bool = False  # ADR-020: always needs an approved Approval for a sensitive call
