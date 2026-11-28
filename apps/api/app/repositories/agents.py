"""Agent Drafts and immutable Agent Versions (ADR-020), always scoped to one organization."""

import uuid
from collections.abc import Sequence

from sqlalchemy import func, or_, select, text

from app.models import AgentDefinition, AgentVersion
from app.repositories.scoped import AppendOnlyRepository, ScopedRepository


class AgentRepository(ScopedRepository[AgentDefinition]):
    model = AgentDefinition

    def get_for_update(self, agent_id: uuid.UUID) -> AgentDefinition | None:
        """The Draft row, locked until the caller commits: serializes edits and publishes."""
        return self.session.scalars(
            self._scoped().where(AgentDefinition.id == agent_id).with_for_update()
        ).one_or_none()

    def find_by_name(self, name: str) -> AgentDefinition | None:
        return self.session.scalars(self._scoped().where(AgentDefinition.name == name)).first()

    def count(self) -> int:
        return (
            self.session.scalar(
                select(func.count())
                .select_from(AgentDefinition)
                .where(AgentDefinition.organization_id == self.scope.organization_id)
            )
            or 0
        )

    def page(self, *, include_archived: bool, limit: int, offset: int) -> Sequence[AgentDefinition]:
        query = self._scoped()
        if not include_archived:
            query = query.where(AgentDefinition.status == "active")
        query = query.order_by(AgentDefinition.name, AgentDefinition.id)
        return self.session.scalars(query.limit(limit).offset(offset)).all()

    def is_referenced(self, agent_id: uuid.UUID) -> bool:
        """Does any Workflow Version of this organization have an ``agent.run`` node pointing at a
        version of this Agent (node config ``agent_version_id``, ADR-019)?"""
        return bool(
            self.session.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM workflow_versions wv "
                    "JOIN agent_versions av ON av.agent_id = :agent "
                    "AND av.organization_id = wv.organization_id "
                    "WHERE wv.organization_id = :org AND jsonb_path_exists(wv.definition, "
                    '\'$.nodes[*] ? (@.type == "agent.run" && '
                    "@.config.agent_version_id == $v)', jsonb_build_object('v', av.id::text)))"
                ),
                {"agent": agent_id, "org": self.scope.organization_id},
            ).scalar_one()
        )


class AgentVersionRepository(AppendOnlyRepository[AgentVersion]):
    model = AgentVersion

    def latest_number(self, agent_id: uuid.UUID) -> int:
        return (
            self.session.scalar(
                select(func.max(AgentVersion.version)).where(
                    AgentVersion.organization_id == self.scope.organization_id,
                    AgentVersion.agent_id == agent_id,
                )
            )
            or 0
        )

    def latest(self, agent_id: uuid.UUID) -> AgentVersion | None:
        return self.session.scalars(
            self._scoped()
            .where(AgentVersion.agent_id == agent_id)
            .order_by(AgentVersion.version.desc())
            .limit(1)
        ).one_or_none()

    def by_number(self, agent_id: uuid.UUID, number: int) -> AgentVersion | None:
        return self.session.scalars(
            self._scoped().where(AgentVersion.agent_id == agent_id, AgentVersion.version == number)
        ).one_or_none()

    def page(self, agent_id: uuid.UUID, *, limit: int, offset: int) -> Sequence[AgentVersion]:
        query = (
            self._scoped()
            .where(AgentVersion.agent_id == agent_id)
            .order_by(AgentVersion.version.desc())
            .limit(limit)
            .offset(offset)
        )
        return self.session.scalars(query).all()

    def existing_ids(self, ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
        """Which of these Agent Versions exist in this organization (others are not revealed)."""
        if not ids:
            return set()
        return set(
            self.session.scalars(
                self._scoped().where(AgentVersion.id.in_(ids)).with_only_columns(AgentVersion.id)
            )
        )

    def by_ids(self, ids: Sequence[uuid.UUID]) -> Sequence[AgentVersion]:
        """These Agent Versions of this organization (ids of other organizations are absent)."""
        if not ids:
            return []
        return self.session.scalars(self._scoped().where(AgentVersion.id.in_(ids))).all()

    def rows(self, ids: Sequence[uuid.UUID]) -> list[tuple[AgentVersion, bool]]:
        """These Agent Versions of this organization with whether their Agent is archived (ADR-027:
        the Evaluator rules read the stored configuration)."""
        if not ids:
            return []
        query = (
            select(AgentVersion, AgentDefinition.status == "archived")
            .join(
                AgentDefinition,
                (AgentDefinition.id == AgentVersion.agent_id)
                & (AgentDefinition.organization_id == AgentVersion.organization_id),
            )
            .where(
                AgentVersion.organization_id == self.scope.organization_id,
                AgentVersion.id.in_(ids),
            )
        )
        return [(version, bool(archived)) for version, archived in self.session.execute(query)]

    def published(
        self, also: Sequence[uuid.UUID] = (), *, limit: int = 50
    ) -> list[tuple[AgentVersion, AgentDefinition]]:
        """ADR-034: the Agent Versions an assistant may propose, with their Agent. The latest
        version of every active (not archived) Agent of this organization, plus the versions in
        ``also`` (ids already on the canvas) when they belong to an active Agent here."""
        latest = (
            select(AgentVersion.agent_id, func.max(AgentVersion.version).label("number"))
            .where(AgentVersion.organization_id == self.scope.organization_id)
            .group_by(AgentVersion.agent_id)
            .subquery()
        )
        query = (
            select(AgentVersion, AgentDefinition)
            .join(
                AgentDefinition,
                (AgentDefinition.id == AgentVersion.agent_id)
                & (AgentDefinition.organization_id == AgentVersion.organization_id),
            )
            .outerjoin(
                latest,
                (latest.c.agent_id == AgentVersion.agent_id)
                & (latest.c.number == AgentVersion.version),
            )
            .where(
                AgentVersion.organization_id == self.scope.organization_id,
                AgentDefinition.status == "active",
                or_(latest.c.number.is_not(None), AgentVersion.id.in_(list(also))),
            )
            .order_by(AgentDefinition.name, AgentVersion.version.desc())
            .limit(limit)
        )
        return [(version, agent) for version, agent in self.session.execute(query)]

    def count(self, agent_id: uuid.UUID) -> int:
        return (
            self.session.scalar(
                select(func.count())
                .select_from(AgentVersion)
                .where(
                    AgentVersion.organization_id == self.scope.organization_id,
                    AgentVersion.agent_id == agent_id,
                )
            )
            or 0
        )
