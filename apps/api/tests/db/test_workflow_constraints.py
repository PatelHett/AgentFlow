import pytest
from db_support import Builder
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


def test_updated_at_moves_forward_when_a_row_changes(session: Session, build: Builder) -> None:
    user_id = build.user()
    session.execute(text("update users set display_name = 'Changed' where id = :i"), {"i": user_id})

    row = session.execute(
        text("select created_at, updated_at from users where id = :i"), {"i": user_id}
    ).one()

    assert row.updated_at > row.created_at


def test_project_names_are_unique_within_an_organization_only(
    session: Session, build: Builder
) -> None:
    org_a, org_b = build.org(), build.org()
    build.project(org_a, "Support")
    build.project(org_b, "Support")  # same name in another org is fine

    with pytest.raises(IntegrityError, match="unique"):
        build.project(org_a, "Support")


def test_workflow_cannot_be_attached_to_another_organizations_project(
    session: Session, build: Builder
) -> None:
    org_a, org_b = build.org(), build.org()
    project_of_b = build.project(org_b)

    with pytest.raises(IntegrityError, match="foreign key"):
        build.workflow(org_a, project_of_b)


def test_workflow_version_is_stored_as_jsonb(session: Session, build: Builder) -> None:
    org = build.org()
    build.version(org, build.workflow(org, build.project(org)))

    column_type = session.execute(
        text(
            "select data_type from information_schema.columns "
            "where table_name = 'workflow_versions' and column_name = 'definition'"
        )
    ).scalar_one()

    assert column_type == "jsonb"


def test_version_numbers_start_at_one_and_are_unique_per_workflow(
    session: Session, build: Builder
) -> None:
    org = build.org()
    workflow = build.workflow(org, build.project(org))
    build.version(org, workflow, 1)

    with pytest.raises(IntegrityError, match="unique"):
        build.version(org, workflow, 1)
    session.rollback()
    with pytest.raises(IntegrityError, match="version_number"):
        build.version(org, workflow, 0)


def test_version_cannot_reference_a_workflow_of_another_organization(
    session: Session, build: Builder
) -> None:
    org_a, org_b = build.org(), build.org()
    workflow_of_b = build.workflow(org_b, build.project(org_b))

    with pytest.raises(IntegrityError, match="foreign key"):
        build.version(org_a, workflow_of_b)


@pytest.mark.parametrize(
    "statement",
    [
        "update workflow_versions set definition = cast('{}' as jsonb)",
        "update workflow_versions set version_number = 99",
        "delete from workflow_versions",
        "truncate workflow_versions cascade",  # a plain TRUNCATE is already refused by FKs
    ],
)
def test_workflow_versions_are_immutable(session: Session, build: Builder, statement: str) -> None:
    org = build.org()
    build.version(org, build.workflow(org, build.project(org)))

    with pytest.raises(IntegrityError, match="immutable"):
        session.execute(text(statement))


def test_workflow_with_versions_cannot_be_deleted(session: Session, build: Builder) -> None:
    org = build.org()
    workflow = build.workflow(org, build.project(org))
    build.version(org, workflow)

    with pytest.raises(IntegrityError, match="foreign key"):
        session.execute(text("delete from workflows where id = :i"), {"i": workflow})
