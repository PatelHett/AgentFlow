import pytest
from db_support import Builder
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


def test_new_execution_defaults_to_pending(session: Session, build: Builder) -> None:
    org, workflow, version = build.runnable()
    execution = build.execution(org, workflow, version)

    status = session.execute(
        text("select status from workflow_executions where id = :i"), {"i": execution}
    ).scalar_one()

    assert status == "PENDING"


@pytest.mark.parametrize(
    "status", ["PENDING", "RUNNING", "WAITING_APPROVAL", "COMPLETED", "FAILED", "CANCELLED"]
)
def test_every_documented_execution_state_is_accepted(
    session: Session, build: Builder, status: str
) -> None:
    org, workflow, version = build.runnable()

    build.execution(org, workflow, version, status=status)


def test_unknown_execution_state_is_rejected(session: Session, build: Builder) -> None:
    org, workflow, version = build.runnable()

    with pytest.raises(IntegrityError, match="status"):
        build.execution(org, workflow, version, status="PAUSED")


def test_execution_cannot_use_a_version_of_a_different_workflow(
    session: Session, build: Builder
) -> None:
    org, workflow, _ = build.runnable()
    other_workflow = build.workflow(org, build.project(org))
    version_of_other = build.version(org, other_workflow)

    with pytest.raises(IntegrityError, match="foreign key"):
        build.execution(org, workflow, version_of_other)


def test_execution_cannot_use_another_organizations_version(
    session: Session, build: Builder
) -> None:
    org_a, workflow_a, _ = build.runnable()
    _, _, version_b = build.runnable()

    with pytest.raises(IntegrityError, match="foreign key"):
        build.execution(org_a, workflow_a, version_b)


def test_temporal_workflow_id_is_unique_per_organization(session: Session, build: Builder) -> None:
    org, workflow, version = build.runnable()
    build.execution(org, workflow, version, temporal_workflow_id="exec-1")

    with pytest.raises(IntegrityError, match="unique"):
        build.execution(org, workflow, version, temporal_workflow_id="exec-1")


def test_execution_cannot_finish_before_it_started(session: Session, build: Builder) -> None:
    org, workflow, version = build.runnable()
    execution = build.execution(org, workflow, version)

    with pytest.raises(IntegrityError, match="finished"):
        session.execute(
            text(
                "update workflow_executions set started_at = now(), "
                "finished_at = now() - interval '1 hour' where id = :i"
            ),
            {"i": execution},
        )


def test_step_attempts_are_unique_per_node_and_start_at_one(
    session: Session, build: Builder
) -> None:
    org, workflow, version = build.runnable()
    execution = build.execution(org, workflow, version)
    build.step(org, execution, "agent_1", attempt=1)
    build.step(org, execution, "agent_1", attempt=2)  # a retry is a new attempt

    with pytest.raises(IntegrityError, match="unique"):
        build.step(org, execution, "agent_1", attempt=2)
    session.rollback()
    with pytest.raises(IntegrityError, match="attempt"):
        build.step(org, execution, "agent_2", attempt=0)


def test_step_must_belong_to_the_same_organization_as_its_execution(
    session: Session, build: Builder
) -> None:
    org_a, workflow_a, version_a = build.runnable()
    execution_a = build.execution(org_a, workflow_a, version_a)
    org_b = build.org()

    with pytest.raises(IntegrityError, match="foreign key"):
        build.step(org_b, execution_a)


def test_unknown_step_state_is_rejected(session: Session, build: Builder) -> None:
    org, workflow, version = build.runnable()
    execution = build.execution(org, workflow, version)

    with pytest.raises(IntegrityError, match="status"):
        build.step(org, execution, status="EXPLODED")
