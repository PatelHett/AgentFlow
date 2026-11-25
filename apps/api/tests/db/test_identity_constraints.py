import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


def insert_user(session: Session, email: str) -> uuid.UUID:
    user_id: uuid.UUID = session.execute(
        text("insert into users (email, display_name) values (:e, 'U') returning id"), {"e": email}
    ).scalar_one()
    return user_id


def insert_org(session: Session, slug: str) -> uuid.UUID:
    org_id: uuid.UUID = session.execute(
        text("insert into organizations (name, slug) values (:s, :s) returning id"), {"s": slug}
    ).scalar_one()
    return org_id


def test_rows_get_uuid_ids_and_timestamps(session: Session) -> None:
    user_id = insert_user(session, "a@example.com")

    row = session.execute(
        text("select id, created_at, updated_at from users where id = :i"), {"i": user_id}
    ).one()

    assert isinstance(row.id, uuid.UUID)
    assert row.created_at is not None and row.updated_at is not None


def test_membership_requires_existing_user_and_organization(session: Session) -> None:
    org_id = insert_org(session, "acme")

    with pytest.raises(IntegrityError, match="foreign key"):
        session.execute(
            text(
                "insert into organization_members (organization_id, user_id, role) "
                "values (:o, gen_random_uuid(), 'viewer')"
            ),
            {"o": org_id},
        )


def test_membership_role_must_be_a_known_role(session: Session) -> None:
    org_id, user_id = insert_org(session, "acme"), insert_user(session, "a@example.com")

    with pytest.raises(IntegrityError, match="role"):
        session.execute(
            text(
                "insert into organization_members (organization_id, user_id, role) "
                "values (:o, :u, 'superuser')"
            ),
            {"o": org_id, "u": user_id},
        )


def test_user_cannot_join_the_same_organization_twice(session: Session) -> None:
    org_id, user_id = insert_org(session, "acme"), insert_user(session, "a@example.com")
    add = text(
        "insert into organization_members (organization_id, user_id, role) values (:o, :u, :r)"
    )
    session.execute(add, {"o": org_id, "u": user_id, "r": "owner"})

    with pytest.raises(IntegrityError, match="unique"):
        session.execute(add, {"o": org_id, "u": user_id, "r": "viewer"})


def test_emails_are_unique_case_insensitively(session: Session) -> None:
    insert_user(session, "Person@Example.com")

    with pytest.raises(IntegrityError, match="unique"):
        insert_user(session, "person@example.com")
