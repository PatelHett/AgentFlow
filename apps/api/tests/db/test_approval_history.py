"""Seam 4 (ADR-014): approval history is immutable in the database.

A decided approval request can never change or disappear; the one permitted write is marking an
approved grant as used (single use). Pending requests cannot be rewritten either.
"""

import uuid

import pytest
from db_support import Builder
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session


def decided(session: Session, build: Builder, status: str = "approved") -> uuid.UUID:
    org, workflow, version = build.runnable()
    execution = build.execution(org, workflow, version)
    approval = build.approval(org, execution)
    user = build.user()
    session.execute(
        text(
            "update approval_requests set status = :s, decided_at = now(), decided_by_id = :u "
            "where id = :i"
        ),
        {"s": status, "u": user, "i": approval},
    )
    return approval


@pytest.mark.parametrize(
    "statement",
    [
        "update approval_requests set status = 'rejected' where id = :i",
        "update approval_requests set decision_comment = 'rewritten' where id = :i",
        "update approval_requests set decided_at = now() - interval '1 day' where id = :i",
        "update approval_requests set requested_action = '{}'::jsonb where id = :i",
        "delete from approval_requests where id = :i",
    ],
)
def test_a_decided_request_cannot_be_changed_or_deleted(
    session: Session, build: Builder, statement: str
) -> None:
    approval = decided(session, build)

    with pytest.raises((DBAPIError, IntegrityError), match="immutable"):
        with session.begin_nested():
            session.execute(text(statement), {"i": approval})


def test_an_approved_grant_can_be_marked_used_once_and_only_once(
    session: Session, build: Builder
) -> None:
    approval = decided(session, build)

    session.execute(
        text("update approval_requests set consumed_at = now() where id = :i"), {"i": approval}
    )
    with pytest.raises((DBAPIError, IntegrityError), match="immutable"):
        with session.begin_nested():
            session.execute(
                text("update approval_requests set consumed_at = now() where id = :i"),
                {"i": approval},
            )


def test_a_rejected_request_can_never_be_marked_used(session: Session, build: Builder) -> None:
    approval = decided(session, build, "rejected")

    with pytest.raises((DBAPIError, IntegrityError)):
        with session.begin_nested():
            session.execute(
                text("update approval_requests set consumed_at = now() where id = :i"),
                {"i": approval},
            )


def test_what_was_asked_cannot_be_rewritten_while_pending(
    session: Session, build: Builder
) -> None:
    org, workflow, version = build.runnable()
    approval = build.approval(org, build.execution(org, workflow, version))

    with pytest.raises((DBAPIError, IntegrityError), match="immutable"):
        with session.begin_nested():
            session.execute(
                text(
                    "update approval_requests set requested_action = '{}'::jsonb where id = :i"
                ),
                {"i": approval},
            )
    with pytest.raises((DBAPIError, IntegrityError), match="immutable"):
        with session.begin_nested():
            session.execute(
                text("update approval_requests set expires_at = expires_at + interval '1 day' "
                     "where id = :i"),
                {"i": approval},
            )
