"""Test helpers for database tests."""

import datetime as dt
import uuid
from pathlib import Path

from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

API_ROOT = Path(__file__).resolve().parents[2]

TEST_SIGNING_KEY = "test-only-signing-key-0123456789-abcdefghijklmnop"
TEST_WEBHOOK_SECRET = "test-only-billing-webhook-secret-0123456789"


class FakeClock:
    """A controllable clock injected into the API so expiry tests never sleep."""

    def __init__(self) -> None:
        self.now = dt.datetime(2030, 1, 1, 12, 0, tzinfo=dt.UTC)

    def __call__(self) -> dt.datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now += dt.timedelta(**kwargs)


def alembic_config(url: URL) -> Config:
    cfg = Config(str(API_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(API_ROOT / "migrations"))
    cfg.set_main_option(
        "sqlalchemy.url", url.render_as_string(hide_password=False).replace("%", "%%")
    )
    return cfg


class Builder:
    """Inserts rows with raw SQL so tests exercise the schema, not the ORM mapping."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self._n = 0

    def _id(self, sql: str, **params: object) -> uuid.UUID:
        return self.session.execute(text(sql), params).scalar_one()  # type: ignore[no-any-return]

    def _next(self) -> int:
        self._n += 1
        return self._n

    def user(self) -> uuid.UUID:
        n = self._next()
        return self._id(
            "insert into users (email, display_name) values (:e, 'U') returning id",
            e=f"u{n}@example.com",
        )

    def org(self) -> uuid.UUID:
        n = self._next()
        return self._id(
            "insert into organizations (name, slug) values (:s, :s) returning id", s=f"org-{n}"
        )

    def member(self, org: uuid.UUID, user: uuid.UUID, role: str = "editor") -> uuid.UUID:
        return self._id(
            "insert into organization_members (organization_id, user_id, role) "
            "values (:o, :u, :r) returning id",
            o=org,
            u=user,
            r=role,
        )

    def project(self, org: uuid.UUID, name: str | None = None) -> uuid.UUID:
        return self._id(
            "insert into projects (organization_id, name) values (:o, :n) returning id",
            o=org,
            n=name or f"project-{self._next()}",
        )

    def workflow(self, org: uuid.UUID, project: uuid.UUID, name: str | None = None) -> uuid.UUID:
        return self._id(
            "insert into workflows (organization_id, project_id, name) "
            "values (:o, :p, :n) returning id",
            o=org,
            p=project,
            n=name or f"workflow-{self._next()}",
        )

    def version(self, org: uuid.UUID, workflow: uuid.UUID, number: int = 1) -> uuid.UUID:
        return self._id(
            "insert into workflow_versions "
            "(organization_id, workflow_id, version_number, definition) "
            "values (:o, :w, :n, cast(:d as jsonb)) returning id",
            o=org,
            w=workflow,
            n=number,
            d='{"nodes": [], "edges": []}',
        )

    def execution(
        self,
        org: uuid.UUID,
        workflow: uuid.UUID,
        version: uuid.UUID,
        *,
        status: str | None = None,
        temporal_workflow_id: str | None = None,
    ) -> uuid.UUID:
        return self._id(
            "insert into workflow_executions "
            "(organization_id, workflow_id, workflow_version_id, trigger_type, "
            " temporal_workflow_id, status) "
            "values (:o, :w, :v, 'manual', :t, coalesce(cast(:s as text), 'PENDING')) returning id",
            o=org,
            w=workflow,
            v=version,
            s=status,
            t=temporal_workflow_id or f"wf-{self._next()}",
        )

    def step(
        self,
        org: uuid.UUID,
        execution: uuid.UUID,
        node_id: str = "node_1",
        attempt: int = 1,
        status: str = "PENDING",
    ) -> uuid.UUID:
        return self._id(
            "insert into execution_steps (organization_id, execution_id, node_id, attempt, status) "
            "values (:o, :e, :n, :a, :s) returning id",
            o=org,
            e=execution,
            n=node_id,
            a=attempt,
            s=status,
        )

    def runnable(self) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
        """An organization with a workflow and one version: returns (org, workflow, version)."""
        org = self.org()
        workflow = self.workflow(org, self.project(org))
        return org, workflow, self.version(org, workflow)

    def agent(self, org: uuid.UUID, name: str | None = None) -> uuid.UUID:
        return self._id(
            "insert into agent_definitions (organization_id, name, config) "
            'values (:o, :n, cast(\'{"model": "gpt"}\' as jsonb)) returning id',
            o=org,
            n=name or f"agent-{self._next()}",
        )

    def agent_version(self, org: uuid.UUID, agent: uuid.UUID, number: int = 1) -> uuid.UUID:
        """A published (immutable) Agent Version of ``agent``."""
        return self._id(
            "insert into agent_versions (organization_id, agent_id, version, config) "
            'values (:o, :a, :n, cast(\'{"model": "gpt-4o-mini"}\' as jsonb)) returning id',
            o=org,
            a=agent,
            n=number,
        )

    def archive_agent(self, agent: uuid.UUID) -> None:
        self.session.execute(
            text("update agent_definitions set status = 'archived' where id = :a"), {"a": agent}
        )

    def connection(
        self,
        org: uuid.UUID,
        user: uuid.UUID,
        *,
        account: str = "me@example.com",
        status: str = "active",
    ) -> uuid.UUID:
        return self._id(
            "insert into integration_connections "
            "(organization_id, connected_by_id, provider, external_account_id, status, "
            " encrypted_credentials, encryption_key_id) "
            "values (:o, :u, 'gmail', :a, :s, decode('deadbeef', 'hex'), 'key-1') returning id",
            o=org,
            u=user,
            a=account,
            s=status,
        )

    def approval(
        self,
        org: uuid.UUID,
        execution: uuid.UUID,
        node_id: str = "approve_1",
        status: str = "pending",
    ) -> uuid.UUID:
        return self._id(
            "insert into approval_requests "
            "(organization_id, execution_id, node_id, status, requested_action, expires_at) "
            'values (:o, :e, :n, :s, cast(\'{"action": "send_email"}\' as jsonb), '
            "        now() + interval '1 day') returning id",
            o=org,
            e=execution,
            n=node_id,
            s=status,
        )
