"""Tenant isolation through the repository interface: org B can never touch org A's rows."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest
from db_support import Builder
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.repositories.errors import NotAMemberError
from app.repositories.identity import IdentityRepository
from app.repositories.scoped import (
    AgentDefinitionRepository,
    ApprovalRequestRepository,
    ExecutionStepRepository,
    IntegrationConnectionRepository,
    OrgScope,
    ProjectRepository,
    WorkflowExecutionRepository,
    WorkflowRepository,
)


@dataclass(frozen=True)
class Case:
    name: str
    repo: type
    table: str
    create_row: Callable[[Builder, uuid.UUID], uuid.UUID]  # raw SQL row owned by the org
    update_to: dict[str, Any]


def execution_in(b: Builder, org: uuid.UUID) -> uuid.UUID:
    workflow = b.workflow(org, b.project(org))
    return b.execution(org, workflow, b.version(org, workflow))


CASES = [
    Case(
        "projects", ProjectRepository, "projects", lambda b, o: b.project(o), {"name": "hijacked"}
    ),
    Case(
        "workflows",
        WorkflowRepository,
        "workflows",
        lambda b, o: b.workflow(o, b.project(o)),
        {"name": "hijacked"},
    ),
    Case(
        "agents",
        AgentDefinitionRepository,
        "agent_definitions",
        lambda b, o: b.agent(o),
        {"name": "hijacked"},
    ),
    Case(
        "connections",
        IntegrationConnectionRepository,
        "integration_connections",
        lambda b, o: b.connection(o, b.user()),
        {"status": "revoked"},
    ),
    Case(
        "executions",
        WorkflowExecutionRepository,
        "workflow_executions",
        execution_in,
        {"status": "FAILED"},
    ),
    Case(
        "steps",
        ExecutionStepRepository,
        "execution_steps",
        lambda b, o: b.step(o, execution_in(b, o)),
        {"status": "FAILED"},
    ),
]
IDS = [c.name for c in CASES]


def scope_for_new_org(session: Session, build: Builder) -> OrgScope:
    org, user = build.org(), build.user()
    build.member(org, user, "owner")
    return IdentityRepository(session).open_scope(user, org)


def snapshot(session: Session, table: str, row_id: uuid.UUID) -> Any:  # noqa: ANN401
    assert table in {c.table for c in CASES}  # only fixed table names are ever interpolated
    query = f"select to_jsonb(t) from {table} t where id = :i"  # noqa: S608
    return session.execute(text(query), {"i": row_id}).scalar_one()


def count_rows(session: Session, table: str, row_id: uuid.UUID) -> int:
    assert table in {c.table for c in CASES}
    query = f"select count(*) from {table} where id = :i"  # noqa: S608
    count: int = session.execute(text(query), {"i": row_id}).scalar_one()
    return count


@pytest.fixture(params=CASES, ids=IDS)
def case(request: pytest.FixtureRequest) -> Case:
    return request.param  # type: ignore[no-any-return]


def test_other_organizations_cannot_read_a_row(
    session: Session, build: Builder, case: Case
) -> None:
    org_a = build.org()
    row_id = case.create_row(build, org_a)
    scope_b = scope_for_new_org(session, build)

    repo_b = case.repo(session, scope_b)

    assert repo_b.get(row_id) is None
    assert row_id not in [row.id for row in repo_b.list()]


def test_owning_organization_can_read_the_same_row(
    session: Session, build: Builder, case: Case
) -> None:
    org_a, user = build.org(), build.user()
    build.member(org_a, user)
    row_id = case.create_row(build, org_a)

    repo_a = case.repo(session, IdentityRepository(session).open_scope(user, org_a))

    assert repo_a.get(row_id) is not None


def test_other_organizations_cannot_update_a_row(
    session: Session, build: Builder, case: Case
) -> None:
    org_a = build.org()
    row_id = case.create_row(build, org_a)
    repo_b = case.repo(session, scope_for_new_org(session, build))
    before = snapshot(session, case.table, row_id)

    assert repo_b.update(row_id, **case.update_to) is None

    after = snapshot(session, case.table, row_id)
    assert after == before


def test_other_organizations_cannot_delete_a_row(
    session: Session, build: Builder, case: Case
) -> None:
    org_a = build.org()
    row_id = case.create_row(build, org_a)
    repo_b = case.repo(session, scope_for_new_org(session, build))

    assert repo_b.delete(row_id) is False

    count = count_rows(session, case.table, row_id)
    assert count == 1


def test_client_supplied_organization_id_is_never_honored(session: Session, build: Builder) -> None:
    victim_org = build.org()
    repo = ProjectRepository(session, scope_for_new_org(session, build))

    with pytest.raises(ValueError, match="organization_id"):
        repo.add(name="evil", organization_id=victim_org)


def test_organization_id_cannot_be_changed_by_update(session: Session, build: Builder) -> None:
    repo = ProjectRepository(session, scope_for_new_org(session, build))
    project = repo.add(name="mine")

    with pytest.raises(ValueError, match="organization_id"):
        repo.update(project.id, organization_id=build.org())


def test_rows_are_created_in_the_scoped_organization(session: Session, build: Builder) -> None:
    scope = scope_for_new_org(session, build)

    project = ProjectRepository(session, scope).add(name="mine")

    assert project.organization_id == scope.organization_id


# --- scope creation requires membership -----------------------------------------------------------
def test_scope_is_granted_to_members_with_their_role(session: Session, build: Builder) -> None:
    org, user = build.org(), build.user()
    build.member(org, user, "viewer")

    scope = IdentityRepository(session).open_scope(user, org)

    assert (scope.organization_id, scope.user_id, scope.role) == (org, user, "viewer")


def test_scope_is_refused_to_non_members(session: Session, build: Builder) -> None:
    org, outsider = build.org(), build.user()

    with pytest.raises(NotAMemberError):
        IdentityRepository(session).open_scope(outsider, org)


def test_membership_in_one_organization_does_not_grant_another(
    session: Session, build: Builder
) -> None:
    org_a, org_b, user = build.org(), build.org(), build.user()
    build.member(org_a, user, "owner")

    with pytest.raises(NotAMemberError):
        IdentityRepository(session).open_scope(user, org_b)


def test_other_organizations_cannot_read_or_lock_an_approval_request(
    session: Session, build: Builder
) -> None:
    """Approval history is append-only, so isolation is checked on read and on the decision lock."""
    org, workflow, version = build.runnable()
    approval = build.approval(org, build.execution(org, workflow, version))
    stranger = ApprovalRequestRepository(session, scope_for_new_org(session, build))

    assert stranger.get(approval) is None
    assert stranger.get_for_update(approval) is None
    assert list(stranger.list()) == []
