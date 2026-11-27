"""Ports the tool runner depends on, plus in-memory adapters for tests and local use.

Production adapters (Postgres) live in the worker, which owns database access.
"""

import uuid
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from agentflow_integrations import Connector, TokenSet
from agentflow_tools.errors import ConnectionUnavailableError, Outcome
from agentflow_tools.spec import PROVIDERS_BY_KIND, ResolvedConnection

Actor = Literal["system", "agent", "user"]


@dataclass(frozen=True)
class ToolIdentity:
    """Who calls: always an organization, usually an execution. Never read from tool arguments."""

    organization_id: uuid.UUID
    actor: Actor = "system"
    execution_id: uuid.UUID | None = None
    node_id: str | None = None
    actor_user_id: uuid.UUID | None = None
    # Execution-level authorization: the tools this execution may use. None = no extra limit.
    authorized_tools: frozenset[str] | None = None
    # The Agent Version on whose behalf an agent calls the tool (ADR-020), for the audit trail.
    agent_version_id: str | None = None


@dataclass(frozen=True)
class ApprovalGrant:
    """Proof that a human approved this side effect (issued by the approval flow, ADR-014)."""

    token: str


@dataclass(frozen=True)
class ToolRequest:
    tool: str
    arguments: dict[str, Any]
    identity: ToolIdentity
    connection_id: str | None = None
    idempotency_key: str | None = None
    approval: ApprovalGrant | None = None
    # ADR-031 override: the Agent holds private-data and egress Tools by Owner/Admin choice, so
    # every call to an Egress Tool needs an Approval, whatever the Tool's normal sensitivity.
    force_egress_approval: bool = False
    # ADR-026: labels of the Untrusted Content and Private Data that entered the Agent's context
    # in this Step, kept by the gateway (trusted code); the model cannot add or remove one.
    source_labels: tuple[str, ...] = ()


@dataclass(frozen=True)
class AuditEntry:
    organization_id: uuid.UUID
    tool: str
    outcome: Outcome
    actor: Actor
    execution_id: uuid.UUID | None = None
    node_id: str | None = None
    actor_user_id: uuid.UUID | None = None
    reason: str | None = None
    arguments: dict[str, Any] = field(default_factory=dict)  # already redacted
    connection_id: str | None = None
    idempotency_key: str | None = None
    duration_ms: int | None = None
    agent_version_id: str | None = None
    details: dict[str, Any] = field(default_factory=dict)  # tool-reported facts, no secrets


class AuditSink(Protocol):
    async def record(self, entry: AuditEntry) -> None: ...


class InMemoryAuditSink:
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    async def record(self, entry: AuditEntry) -> None:
        self.entries.append(entry)


class ToolPermissions(Protocol):
    """Organization-level grants: which tools an organization has enabled."""

    async def is_granted(self, organization_id: uuid.UUID, tool: str) -> bool: ...

    async def granted_tools(self, organization_id: uuid.UUID) -> frozenset[str]: ...


class InMemoryToolPermissions:
    def __init__(self, grants: dict[uuid.UUID, set[str]] | None = None) -> None:
        self._grants = {org: set(tools) for org, tools in (grants or {}).items()}

    def grant(self, organization_id: uuid.UUID, tool: str) -> None:
        self._grants.setdefault(organization_id, set()).add(tool)

    def revoke(self, organization_id: uuid.UUID, tool: str) -> None:
        self._grants.get(organization_id, set()).discard(tool)

    async def is_granted(self, organization_id: uuid.UUID, tool: str) -> bool:
        return tool in self._grants.get(organization_id, set())

    async def granted_tools(self, organization_id: uuid.UUID) -> frozenset[str]:
        return frozenset(self._grants.get(organization_id, set()))


@dataclass(frozen=True)
class StoredResult:
    request_hash: str
    result: dict[str, Any]


class IdempotencyStore(Protocol):
    async def get(self, organization_id: uuid.UUID, tool: str, key: str) -> StoredResult | None: ...

    async def put(
        self, organization_id: uuid.UUID, tool: str, key: str, stored: StoredResult
    ) -> None: ...


class InMemoryIdempotencyStore:
    def __init__(self) -> None:
        self._rows: dict[tuple[uuid.UUID, str, str], StoredResult] = {}

    async def get(self, organization_id: uuid.UUID, tool: str, key: str) -> StoredResult | None:
        return self._rows.get((organization_id, tool, key))

    async def put(
        self, organization_id: uuid.UUID, tool: str, key: str, stored: StoredResult
    ) -> None:
        self._rows.setdefault((organization_id, tool, key), stored)


class ConnectionResolver(Protocol):
    """Resolves a connection of ONE organization; another organization's id must not resolve.

    ADR-033: a connection is personal. It resolves only for its owner, the execution's *acting
    user* (manual run: who started it; schedule: its creator; webhook: its creator). A resolver
    that is given an ``execution_id`` derives that user itself from the execution (trusted data);
    ``acting_user_id`` is the caller's claim for callers that have no execution row. With neither,
    nothing resolves."""

    async def resolve(
        self,
        organization_id: uuid.UUID,
        connection_id: str,
        kind: str,
        *,
        execution_id: uuid.UUID | None = None,
        acting_user_id: uuid.UUID | None = None,
    ) -> ResolvedConnection: ...


class InMemoryConnectionResolver:
    """Test double. ``default_acting_user`` is who every execution without an explicit
    ``set_acting_user`` acts as unless the caller names one (the Postgres adapter reads it from
    the execution row and ignores the caller's claim)."""

    def __init__(self, default_acting_user: uuid.UUID | None = None) -> None:
        self._default_acting = default_acting_user
        self._connections: dict[tuple[uuid.UUID, str], ResolvedConnection] = {}
        self._owners: dict[tuple[uuid.UUID, str], uuid.UUID] = {}
        self._acting: dict[uuid.UUID, uuid.UUID] = {}

    def add(
        self,
        organization_id: uuid.UUID,
        connection_id: str,
        connector: Connector,
        tokens: TokenSet,
        *,
        owner_user_id: uuid.UUID,
    ) -> None:
        self._connections[(organization_id, connection_id)] = ResolvedConnection(
            connection_id, connector.provider, connector, tokens
        )
        self._owners[(organization_id, connection_id)] = owner_user_id

    def set_acting_user(self, execution_id: uuid.UUID, user_id: uuid.UUID) -> None:
        self._acting[execution_id] = user_id

    async def resolve(
        self,
        organization_id: uuid.UUID,
        connection_id: str,
        kind: str,
        *,
        execution_id: uuid.UUID | None = None,
        acting_user_id: uuid.UUID | None = None,
    ) -> ResolvedConnection:
        found = self._connections.get((organization_id, connection_id))
        acting = (
            self._acting.get(execution_id, acting_user_id or self._default_acting)
            if execution_id is not None
            else acting_user_id
        )
        owner = self._owners.get((organization_id, connection_id))
        if (
            found is None
            or acting is None
            or owner != acting
            or found.provider not in PROVIDERS_BY_KIND.get(kind, ())
        ):
            raise ConnectionUnavailableError("connection is not available to this organization")
        return found


class ApprovalVerifier(Protocol):
    """Checks and consumes an approval grant for one tool call (ADR-014).

    A grant is valid only if it was approved by a person, has not expired, has not been used, and
    is bound to exactly this organization, execution, tool and arguments digest. A successful
    ``verify`` uses the grant up: a second call with the same grant returns False.
    """

    async def verify(
        self,
        organization_id: uuid.UUID,
        grant: ApprovalGrant,
        tool: str,
        arguments_digest: str,
        execution_id: uuid.UUID | None,
    ) -> bool: ...


class RejectAllApprovals:
    """Default when no approval mechanism is wired: no grant is ever valid."""

    async def verify(
        self,
        organization_id: uuid.UUID,
        grant: ApprovalGrant,
        tool: str,
        arguments_digest: str,
        execution_id: uuid.UUID | None,
    ) -> bool:
        return False
