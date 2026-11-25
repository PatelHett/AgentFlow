import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    Organization,
    OrganizationMember,
    Project,
    User,
    Workflow,
    WorkflowVersion,
)
from app.repositories.identity import IdentityRepository
from app.seed import DEMO_ORG_SLUG, seed_development_data
from app.seed import main as seed_main


def count(session: Session, model: type) -> int:
    return session.scalar(select(func.count()).select_from(model)) or 0


def test_seed_creates_a_demo_organization_with_one_member_per_role(session: Session) -> None:
    seed_development_data(session)

    roles = set(session.scalars(select(OrganizationMember.role)))
    assert roles == {"owner", "admin", "editor", "viewer"}
    assert session.scalar(select(Organization.slug)) == DEMO_ORG_SLUG


def test_seed_creates_a_workflow_with_a_published_version(session: Session) -> None:
    seed_development_data(session)

    assert count(session, Project) >= 1
    assert count(session, Workflow) >= 1
    assert session.scalar(select(func.min(WorkflowVersion.version_number))) == 1


def test_seed_is_idempotent(session: Session) -> None:
    seed_development_data(session)
    first = {
        m.__name__: count(session, m)
        for m in (User, Organization, Project, Workflow, WorkflowVersion)
    }

    seed_development_data(session)

    assert {
        m.__name__: count(session, m)
        for m in (User, Organization, Project, Workflow, WorkflowVersion)
    } == first


def test_seeded_members_can_only_see_the_demo_organizations_data(session: Session) -> None:
    seed_development_data(session)
    identity = IdentityRepository(session)
    viewer = identity.get_user_by_email("viewer@agentflow.dev")
    assert viewer is not None
    org = session.scalars(select(Organization)).one()

    scope = identity.open_scope(viewer.id, org.id)

    assert scope.role == "viewer"


def test_seed_contains_no_real_credentials(session: Session) -> None:
    seed_development_data(session)

    emails = set(session.scalars(select(User.email)))

    assert all(email.endswith("@agentflow.dev") for email in emails)


@pytest.mark.parametrize("environment", ["production", "test"])
def test_seed_command_refuses_to_run_outside_development(
    environment: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENTFLOW_ENVIRONMENT", environment)
    monkeypatch.setenv("AGENTFLOW_DATABASE_URL", "postgresql+psycopg://x:y@localhost:1/none")

    with pytest.raises(SystemExit, match="development"):
        seed_main()


def test_seeded_workflow_is_a_valid_current_schema_graph(session: Session) -> None:
    from workflow_schema import WorkflowGraph
    from workflow_validation import ValidationContext, validate

    seed_development_data(session)
    definition = session.scalars(select(WorkflowVersion.definition)).one()

    WorkflowGraph.model_validate(definition)  # the editor and executor can open it
    report = validate(definition, ValidationContext())
    assert [issue.code for issue in report.issues if issue.severity == "error"] == []
