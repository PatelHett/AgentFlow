"""Loading an immutable Agent Version by id for the ``agent.run`` executor (ADR-020).

The version is always loaded by id and organization, never by name, so editing, renaming or
archiving the Agent can never change what a saved Workflow runs. SQLAlchemy Core over the
migrated schema, like the other worker adapters; the worker never imports the API.
"""

import asyncio
import uuid
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any, Protocol

from sqlalchemy import Engine, MetaData, Table, select


@dataclass(frozen=True)
class AgentVersionRecord:
    id: uuid.UUID
    agent_id: uuid.UUID
    version: int
    config: dict[str, Any]  # validated by the executor against AgentSettings
    # the Agent is archived: a Delegation refuses it (ADR-025). Not part of the immutable version.
    archived: bool = field(default=False, compare=False)


class AgentVersionLoader(Protocol):
    async def load(
        self, organization_id: uuid.UUID, version_id: uuid.UUID
    ) -> AgentVersionRecord | None:
        """The version, or None when it does not exist in this organization."""
        ...


class InMemoryAgentVersionLoader:
    """For tests and local use."""

    def __init__(self) -> None:
        self._rows: dict[tuple[uuid.UUID, uuid.UUID], AgentVersionRecord] = {}

    def add(
        self,
        organization_id: uuid.UUID,
        config: dict[str, Any],
        *,
        archived: bool = False,
        agent_id: uuid.UUID | None = None,
    ) -> uuid.UUID:
        version_id = uuid.uuid4()
        self._rows[(organization_id, version_id)] = AgentVersionRecord(
            version_id, agent_id or uuid.uuid4(), 1, dict(config), archived
        )
        return version_id

    async def load(
        self, organization_id: uuid.UUID, version_id: uuid.UUID
    ) -> AgentVersionRecord | None:
        return self._rows.get((organization_id, version_id))


class PostgresAgentVersionLoader:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @cached_property
    def _versions(self) -> Table:
        return Table("agent_versions", MetaData(), autoload_with=self._engine)

    @cached_property
    def _agents(self) -> Table:
        return Table("agent_definitions", MetaData(), autoload_with=self._engine)

    def _load(self, organization_id: uuid.UUID, version_id: uuid.UUID) -> AgentVersionRecord | None:
        v = self._versions.c
        a = self._agents.c
        with self._engine.connect() as conn:
            row = conn.execute(
                select(v.id, v.agent_id, v.version, v.config, a.status)
                .join(self._agents, a.id == v.agent_id)
                .where(v.id == version_id, v.organization_id == organization_id)
            ).first()
        return (
            None
            if row is None
            else AgentVersionRecord(
                row.id, row.agent_id, row.version, row.config, row.status == "archived"
            )
        )

    async def load(
        self, organization_id: uuid.UUID, version_id: uuid.UUID
    ) -> AgentVersionRecord | None:
        return await asyncio.to_thread(self._load, organization_id, version_id)
