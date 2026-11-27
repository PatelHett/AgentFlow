"""Organization-level tool grants (ADR-012) and the tool catalogue the validator and the
generator see. Registration itself is trusted code (`agentflow_tools.default_tool_registry`)."""

import uuid
from collections.abc import Mapping
from functools import lru_cache
from typing import Any

from sqlalchemy.orm import Session

from agentflow_tools import ToolDescriptor, ToolRegistry, UnknownToolError, default_tool_registry
from agentflow_tools.validation import agent_version_info, tool_infos
from app.models.enums import ConnectionStatus
from app.repositories.agents import AgentVersionRepository
from app.repositories.scoped import (
    AuditLogRepository,
    IntegrationConnectionRepository,
    OrgScope,
    ToolGrantRepository,
)
from app.schemas.tools import ToolResponse
from app.services.authorization import Permission, require
from app.services.errors import NotFoundError
from workflow_validation import (
    AgentVersionInfo,
    IntegrationConnection,
    ValidationContext,
    agent_version_ids,
)


@lru_cache
def registered_tools() -> ToolRegistry:
    """The sealed registry of built-in tools (no destinations allowed, no model attached: the API
    only describes tools, the worker runs them)."""
    return default_tool_registry()


def _response(descriptor: ToolDescriptor, enabled: bool) -> ToolResponse:
    return ToolResponse(
        name=descriptor.name,
        description=descriptor.description,
        enabled=enabled,
        requires_approval=descriptor.requires_approval,
        sensitive=descriptor.sensitive,
        idempotent=descriptor.idempotent,
        side_effects=descriptor.side_effects,
        connection_kind=descriptor.connection_kind,
        input_schema=descriptor.input_schema,
        output_schema=descriptor.output_schema,
    )


class ToolService:
    def __init__(
        self, session: Session, scope: OrgScope, registry: ToolRegistry | None = None
    ) -> None:
        self._db = session
        self._scope = scope
        self._registry = registry or registered_tools()
        self._grants = ToolGrantRepository(session, scope)
        self._audit = AuditLogRepository(session, scope)

    def list_tools(self) -> list[ToolResponse]:
        require(self._scope, Permission.TOOLS_READ)
        enabled = self._grants.names()
        return [_response(d, d.name in enabled) for d in self._registry.describe_all()]

    def _descriptor(self, name: str) -> ToolDescriptor:
        try:
            return self._registry.describe(name)
        except UnknownToolError:
            raise NotFoundError("tool") from None

    def enable(self, name: str) -> ToolResponse:
        require(self._scope, Permission.TOOLS_MANAGE)
        descriptor = self._descriptor(name)
        if self._grants.find(name) is None:
            self._grants.add(tool_name=name, granted_by_id=self._scope.user_id)
            self._audit.record("tool.enabled", "tool", details={"tool": name})
            self._db.commit()
        return _response(descriptor, True)

    def disable(self, name: str) -> None:
        require(self._scope, Permission.TOOLS_MANAGE)
        self._descriptor(name)
        grant = self._grants.find(name)
        if grant is not None:
            self._grants.delete(grant.id)
            self._audit.record("tool.disabled", "tool", details={"tool": name})
            self._db.commit()

    def validation_context(self, definition: Mapping[str, Any] | None = None) -> ValidationContext:
        """What the ADR-007 validator and the ADR-009 generator may know: the registered tools,
        which of them this organization enabled, and the caller's own active connections. With a
        ``definition``, also the Agent Versions of this organization its ``agent.run`` nodes name
        (ADR-019/020); an id of another organization is reported as unknown, never confirmed."""
        agent_versions: tuple[AgentVersionInfo, ...] | None = None
        if definition is not None:
            ids: list[uuid.UUID] = []
            for raw in agent_version_ids(definition):
                try:
                    ids.append(uuid.UUID(raw))
                except ValueError:
                    continue
            rows = AgentVersionRepository(self._db, self._scope).rows(ids)
            infos = {
                v.id: agent_version_info(
                    str(v.id), v.config, self._registry, agent_id=str(v.agent_id), archived=gone
                )
                for v, gone in rows
            }
            agent_versions = tuple(infos[i] for i in ids if i in infos)
        # ADR-033: a connection is personal, so only the caller's own are available to a workflow
        # they validate (and later run); someone else's is reported as unavailable.
        connections = IntegrationConnectionRepository(self._db, self._scope).owned_by(
            self._scope.user_id
        )
        return ValidationContext(
            connections=tuple(
                IntegrationConnection(
                    id=str(row.id), provider=row.provider, permissions=frozenset(row.scopes or [])
                )
                for row in connections
                if row.status == ConnectionStatus.ACTIVE.value
            ),
            tools=tool_infos(self._registry, self._grants.names()),
            agent_versions=agent_versions,
        )
