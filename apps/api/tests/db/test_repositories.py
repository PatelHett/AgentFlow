"""Repository behavior through public interfaces (CRUD, JSONB round trips, append-only data)."""

import datetime as dt
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest
from db_support import Builder
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.enums import Role
from app.repositories.identity import IdentityRepository
from app.repositories.scoped import (
    AgentDefinitionRepository,
    ApprovalRequestRepository,
    AuditLogRepository,
    ExecutionStepRepository,
    IntegrationConnectionRepository,
    OrgScope,
    ProjectRepository,
    WorkflowExecutionRepository,
    WorkflowRepository,
    WorkflowVersionRepository,
)


@pytest.fixture
def scope(session: Session, build: Builder) -> OrgScope:
    org, user = build.org(), build.user()
    build.member(org, user, "owner")
    return IdentityRepository(session).open_scope(user, org)


@dataclass(frozen=True)
class CrudCase:
    name: str
    repo: type
    new_fields: Callable[[Builder, OrgScope], dict[str, Any]]
    changes: Callable[[Builder, OrgScope], dict[str, Any]]


def a_version(b: Builder, scope: OrgScope) -> tuple[uuid.UUID, uuid.UUID]:
    workflow = b.workflow(scope.organization_id, b.project(scope.organization_id))
    return workflow, b.version(scope.organization_id, workflow)


def an_execution(b: Builder, scope: OrgScope) -> uuid.UUID:
    workflow, version = a_version(b, scope)
    return b.execution(scope.organization_id, workflow, version)


def execution_fields(b: Builder, scope: OrgScope) -> dict[str, Any]:
    workflow, version = a_version(b, scope)
    return {
        "workflow_id": workflow,
        "workflow_version_id": version,
        "trigger_type": "manual",
        "temporal_workflow_id": f"exec-{uuid.uuid4()}",
        "input": {"prompt": "hi"},
    }


CRUD_CASES = [
    CrudCase(
        "projects",
        ProjectRepository,
        lambda b, s: {"name": "Support", "description": "d"},
        lambda b, s: {"name": "Renamed"},
    ),
    CrudCase(
        "workflows",
        WorkflowRepository,
        lambda b, s: {"project_id": b.project(s.organization_id), "name": "Triage"},
        lambda b, s: {"description": "now documented"},
    ),
    CrudCase(
        "agents",
        AgentDefinitionRepository,
        lambda b, s: {"name": "Summarizer", "config": {"model": "m", "tools": ["email.search"]}},
        lambda b, s: {"config": {"model": "m2", "tools": []}},
    ),
    CrudCase(
        "connections",
        IntegrationConnectionRepository,
        lambda b, s: {
            "connected_by_id": s.user_id,
            "provider": "gmail",
            "external_account_id": "me@example.com",
            "encrypted_credentials": b"\x01\x02",
            "encryption_key_id": "k1",
            "scopes": ["gmail.readonly"],
        },
        lambda b, s: {"status": "revoked"},
    ),
    CrudCase(
        "executions",
        WorkflowExecutionRepository,
        execution_fields,
        lambda b, s: {"status": "RUNNING", "started_at": dt.datetime.now(dt.UTC)},
    ),
    CrudCase(
        "steps",
        ExecutionStepRepository,
        lambda b, s: {
            "execution_id": an_execution(b, s),
            "node_id": "agent_1",
            "details": {"tokens": 12},
        },
        lambda b, s: {"status": "COMPLETED", "output": {"ok": True}},
    ),
    CrudCase(
        "approvals",
        ApprovalRequestRepository,
        lambda b, s: {
            "execution_id": an_execution(b, s),
            "node_id": "approve_1",
            "requested_action": {"action": "send_email"},
            "expires_at": dt.datetime.now(dt.UTC) + dt.timedelta(days=1),
        },
        lambda b, s: {
            "status": "approved",
            "decided_by_id": s.user_id,
            "decided_at": dt.datetime.now(dt.UTC),
        },
    ),
]


@pytest.fixture(params=CRUD_CASES, ids=[c.name for c in CRUD_CASES])
def crud(request: pytest.FixtureRequest) -> CrudCase:
    return request.param  # type: ignore[no-any-return]


def test_create_read_update_delete(
    session: Session, build: Builder, scope: OrgScope, crud: CrudCase
) -> None:
    repo = crud.repo(session, scope)

    created = repo.add(**crud.new_fields(build, scope))
    assert repo.get(created.id) is created
    assert created.id in [row.id for row in repo.list()]

    updated = repo.update(created.id, **crud.changes(build, scope))
    assert updated is not None
    for key, value in crud.changes(build, scope).items():
        if not isinstance(value, dt.datetime):
            assert getattr(updated, key) == value

    assert repo.delete(created.id) is True
    assert repo.get(created.id) is None
    assert repo.delete(created.id) is False


def test_jsonb_documents_round_trip_unchanged(session: Session, scope: OrgScope) -> None:
    config = {"model": "m", "nested": {"list": [1, 2, {"k": None}], "unicode": "héllo"}}
    repo = AgentDefinitionRepository(session, scope)
    agent = repo.add(name="doc", config=config)

    session.expire_all()

    assert repo.get(agent.id).config == config  # type: ignore[union-attr]


def test_created_rows_have_timestamps_and_updates_move_updated_at(
    session: Session, scope: OrgScope
) -> None:
    repo = ProjectRepository(session, scope)
    project = repo.add(name="clock")
    session.refresh(project)
    assert project.created_at is not None

    repo.update(project.id, name="clock2")
    session.refresh(project)

    assert project.updated_at > project.created_at


def test_list_is_ordered_and_paginated(session: Session, scope: OrgScope) -> None:
    repo = ProjectRepository(session, scope)
    names = [repo.add(name=f"p{i}").name for i in range(5)]

    first = [p.name for p in repo.list(limit=2)]
    rest = [p.name for p in repo.list(limit=10, offset=2)]

    assert first + rest == names


def test_duplicate_names_surface_as_integrity_errors(session: Session, scope: OrgScope) -> None:
    repo = ProjectRepository(session, scope)
    repo.add(name="dup")

    with pytest.raises(IntegrityError):
        repo.add(name="dup")


def test_workflow_rejects_a_project_from_another_organization(
    session: Session, build: Builder, scope: OrgScope
) -> None:
    foreign_project = build.project(build.org())

    with pytest.raises(IntegrityError, match="foreign key"):
        WorkflowRepository(session, scope).add(project_id=foreign_project, name="sneaky")


# --- workflow versions: append-only, auto-numbered ------------------------------------------------
def test_versions_are_numbered_sequentially_per_workflow(
    session: Session, build: Builder, scope: OrgScope
) -> None:
    workflow = build.workflow(scope.organization_id, build.project(scope.organization_id))
    other = build.workflow(scope.organization_id, build.project(scope.organization_id))
    repo = WorkflowVersionRepository(session, scope)

    v1 = repo.create_next(workflow, {"nodes": [], "edges": []})
    v2 = repo.create_next(workflow, {"nodes": [{"id": "a"}], "edges": []})
    o1 = repo.create_next(other, {"nodes": [], "edges": []})

    assert (v1.version_number, v2.version_number, o1.version_number) == (1, 2, 1)
    assert v1.created_by_id == scope.user_id
    assert [v.version_number for v in repo.list_for_workflow(workflow)] == [1, 2]


def test_version_repository_exposes_no_way_to_modify_versions() -> None:
    assert not hasattr(WorkflowVersionRepository, "update")
    assert not hasattr(WorkflowVersionRepository, "delete")


def test_cannot_create_a_version_for_another_organizations_workflow(
    session: Session, build: Builder, scope: OrgScope
) -> None:
    other_org = build.org()
    foreign_workflow = build.workflow(other_org, build.project(other_org))

    with pytest.raises(LookupError):
        WorkflowVersionRepository(session, scope).create_next(foreign_workflow, {"nodes": []})


# --- audit log: append-only -----------------------------------------------------------------------
def test_audit_entries_can_be_appended_and_listed_newest_first(
    session: Session, scope: OrgScope
) -> None:
    repo = AuditLogRepository(session, scope)

    repo.record("workflow.created", "workflow", resource_id=uuid.uuid4(), details={"n": 1})
    second = repo.record("workflow.updated", "workflow")

    entries = repo.list()
    assert entries[0].id == second.id
    assert second.actor_user_id == scope.user_id and second.actor_type == "user"
    assert not hasattr(AuditLogRepository, "update") and not hasattr(AuditLogRepository, "delete")


# --- identity -------------------------------------------------------------------------------------
def test_creating_an_organization_makes_the_creator_its_owner(session: Session) -> None:
    identity = IdentityRepository(session)
    user = identity.create_user(email="Founder@Example.com", display_name="Founder")

    org = identity.create_organization(name="Acme", slug="acme", owner_id=user.id)

    scope = identity.open_scope(user.id, org.id)
    assert scope.role == Role.OWNER


def test_users_are_found_by_email_case_insensitively(session: Session) -> None:
    identity = IdentityRepository(session)
    user = identity.create_user(email="Person@Example.com", display_name="P")

    assert identity.get_user_by_email("person@example.COM") is user
    assert identity.get_user_by_email("nobody@example.com") is None
