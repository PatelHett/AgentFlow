"""A rig for the ADR-026 memory tests: the real memory Tools, runner and Postgres store on the real
migrated schema, with an in-memory audit sink and a fake approval verifier."""

import json
import uuid
from typing import Any

from db_support import Builder
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from agentflow_tools import (
    ApprovalGrant,
    BuiltinDependencies,
    InMemoryAuditSink,
    InMemoryToolPermissions,
    ToolIdentity,
    ToolRequest,
    ToolRunner,
    default_tool_registry,
)
from worker.memory_store import PostgresMemoryStore

AGENT_VERSION = "11111111-1111-1111-1111-111111111111"
MEMORY_TOOLS = ("memory.read", "memory.write", "memory.delete", "memory.list")


class AllowApprovals:
    """Stands in for ADR-014: any grant is valid (the grant itself is tested in ADR-014's suite)."""

    async def verify(
        self,
        organization_id: uuid.UUID,
        grant: ApprovalGrant,
        tool: str,
        arguments_digest: str,
        execution_id: uuid.UUID | None,
    ) -> bool:
        return True


def _builder(session: Session) -> Builder:
    build = Builder(session)
    build._n = uuid.uuid4().int % 10**12  # noqa: SLF001 (unique slugs across builders)
    return build


class MemoryWorld:
    """Two organizations, two members of the first, executions started by a user or a schedule."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        with Session(engine) as session:
            build = _builder(session)
            self.org_a, self.org_b = build.org(), build.org()
            self.alice, self.bob = build.user(), build.user()
            build.member(self.org_a, self.alice, "editor")
            build.member(self.org_a, self.bob, "editor")
            session.commit()
        self.store = PostgresMemoryStore(engine)
        self.audit = InMemoryAuditSink()
        granted = {self.org_a: set(MEMORY_TOOLS), self.org_b: set(MEMORY_TOOLS)}
        self.permissions = InMemoryToolPermissions(granted)
        self.runner = ToolRunner(
            default_tool_registry(BuiltinDependencies(memory=self.store)),
            self.permissions,
            self.audit,
            approvals=AllowApprovals(),
        )
        self.enable(self.org_a)
        self.enable(self.org_b)

    # -- setup ----------------------------------------------------------------------------

    def enable(self, org: uuid.UUID, enabled: bool = True, retention_days: int = 90) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "insert into organization_memory_settings "
                    "(organization_id, memory_enabled, retention_days) values (:o, :e, :r) "
                    "on conflict (organization_id) do update set memory_enabled = :e, "
                    "retention_days = :r"
                ),
                {"o": org, "e": enabled, "r": retention_days},
            )

    def execution(
        self,
        org: uuid.UUID | None = None,
        *,
        user: uuid.UUID | None = None,
        status: str = "RUNNING",
    ) -> uuid.UUID:
        org = org or self.org_a
        with Session(self.engine) as session:
            build = _builder(session)
            workflow = build.workflow(org, build.project(org))
            version = session.execute(
                text(
                    "insert into workflow_versions "
                    "(organization_id, workflow_id, version_number, definition) "
                    "values (:o, :w, 1, cast(:d as jsonb)) returning id"
                ),
                {"o": org, "w": workflow, "d": json.dumps({"nodes": [], "edges": []})},
            ).scalar_one()
            execution = build.execution(org, workflow, version, status=status)
            session.execute(
                text("update workflow_executions set created_by_id = :u where id = :e"),
                {"u": user, "e": execution},
            )
            session.commit()
        return execution

    def finish(self, execution: uuid.UUID, status: str) -> None:
        """End the execution the way the worker does (``finish_execution``)."""
        from agentflow_execution import ExecutionStatus
        from worker.postgres_store import PostgresExecutionStore

        with self.engine.connect() as conn:
            org = conn.execute(
                text("select organization_id from workflow_executions where id = :e"),
                {"e": execution},
            ).scalar_one()
        PostgresExecutionStore(self.engine).finish_execution(
            org, execution, ExecutionStatus(status), None, None
        )

    # -- calls ----------------------------------------------------------------------------

    def request(
        self,
        tool: str,
        arguments: dict[str, Any],
        *,
        org: uuid.UUID | None = None,
        execution: uuid.UUID,
        node: str = "agent-1",
        labels: tuple[str, ...] = (),
        approved: bool = True,
    ) -> ToolRequest:
        return ToolRequest(
            tool=tool,
            arguments=arguments,
            identity=ToolIdentity(
                organization_id=org or self.org_a,
                actor="agent",
                execution_id=execution,
                node_id=node,
                agent_version_id=AGENT_VERSION,
            ),
            approval=ApprovalGrant("approved") if approved else None,
            source_labels=labels,
        )

    async def call(self, tool: str, arguments: dict[str, Any], **kw: Any) -> dict[str, Any]:  # noqa: ANN401
        return await self.runner.run(self.request(tool, arguments, **kw))

    def rows(self, where: str = "true", **params: object) -> list[Any]:
        with self.engine.connect() as conn:
            return list(
                conn.execute(
                    text(
                        "select * from memory_entries where organization_id in (:wa, :wb) "  # noqa: S608 (fragments are constants built here, values are bound)
                        f"and ({where})"
                    ),
                    {"wa": self.org_a, "wb": self.org_b, **params},
                )
                .mappings()
                .all()
            )

    def age(self, days: int) -> None:
        """Move every expiry back by ``days``: a clock the test controls."""
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "update memory_entries set expires_at = expires_at - make_interval(days => :d)"
                    " where expires_at is not null"
                ),
                {"d": days},
            )
