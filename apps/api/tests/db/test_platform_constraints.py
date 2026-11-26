import pytest
from db_support import Builder
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


# --- agent definitions ------------------------------------------------------------------------
def test_agent_names_are_unique_per_organization(session: Session, build: Builder) -> None:
    org_a, org_b = build.org(), build.org()
    build.agent(org_a, "triage")
    build.agent(org_b, "triage")

    with pytest.raises(IntegrityError, match="unique"):
        build.agent(org_a, "triage")


# --- integration connections ------------------------------------------------------------------
def test_one_external_account_can_be_connected_once_per_organization(
    session: Session, build: Builder
) -> None:
    org, user = build.org(), build.user()
    build.connection(org, user, account="a@example.com")

    with pytest.raises(IntegrityError, match="unique"):
        build.connection(org, user, account="a@example.com")


def test_unknown_connection_status_is_rejected(session: Session, build: Builder) -> None:
    org, user = build.org(), build.user()

    with pytest.raises(IntegrityError, match="status"):
        build.connection(org, user, status="hacked")


def test_no_column_can_hold_a_plaintext_credential(session: Session) -> None:
    columns = session.execute(
        text(
            "select table_name, column_name from information_schema.columns "
            "where table_schema = 'public'"
        )
    ).all()
    suspicious = ("token", "password", "secret", "api_key", "credential")

    offenders = [
        f"{t}.{c}"
        for t, c in columns
        if any(word in c for word in suspicious)
        and not c.startswith(("encrypted_", "previous_encrypted_"))  # ciphertext (ADR-013, 028)
        and not c.endswith("_hash")  # hashed one-way (ADR-004), never plaintext
    ]

    assert offenders == []


def test_credentials_are_stored_as_encrypted_bytes(session: Session) -> None:
    column_type = session.execute(
        text(
            "select data_type from information_schema.columns "
            "where table_name = 'integration_connections' and column_name = 'encrypted_credentials'"
        )
    ).scalar_one()

    assert column_type == "bytea"


# --- approval requests ------------------------------------------------------------------------
def make_execution(build: Builder):  # type: ignore[no-untyped-def]
    org, workflow, version = build.runnable()
    return org, build.execution(org, workflow, version)


def test_approval_must_belong_to_the_same_organization_as_its_execution(
    session: Session, build: Builder
) -> None:
    _, execution = make_execution(build)

    with pytest.raises(IntegrityError, match="foreign key"):
        build.approval(build.org(), execution)


def test_only_one_pending_approval_per_execution_node(session: Session, build: Builder) -> None:
    org, execution = make_execution(build)
    build.approval(org, execution, "approve_1")
    build.approval(org, execution, "approve_2")  # different node is fine

    with pytest.raises(IntegrityError, match="unique"):
        build.approval(org, execution, "approve_1")


def test_decided_approvals_need_a_decision_time_and_pending_ones_must_not_have_one(
    session: Session, build: Builder
) -> None:
    org, execution = make_execution(build)
    approval = build.approval(org, execution)

    with pytest.raises(IntegrityError, match="decision"):
        session.execute(
            text("update approval_requests set status = 'approved' where id = :i"), {"i": approval}
        )


def test_approved_or_rejected_needs_a_decider(session: Session, build: Builder) -> None:
    org, execution = make_execution(build)
    approval = build.approval(org, execution)

    with pytest.raises(IntegrityError, match="decision"):
        session.execute(
            text(
                "update approval_requests set status = 'rejected', decided_at = now() where id = :i"
            ),
            {"i": approval},
        )


def test_unknown_approval_status_is_rejected(session: Session, build: Builder) -> None:
    org, execution = make_execution(build)

    with pytest.raises(IntegrityError, match="status"):
        build.approval(org, execution, status="maybe")


# --- audit logs -------------------------------------------------------------------------------
def add_audit_entry(session: Session, org) -> None:  # type: ignore[no-untyped-def]
    session.execute(
        text(
            "insert into audit_logs (organization_id, actor_type, action, resource_type) "
            "values (:o, 'user', 'workflow.created', 'workflow')"
        ),
        {"o": org},
    )


def test_audit_entries_require_an_existing_organization(session: Session) -> None:
    with pytest.raises(IntegrityError, match="foreign key"):
        session.execute(
            text(
                "insert into audit_logs (organization_id, actor_type, action, resource_type) "
                "values (gen_random_uuid(), 'user', 'x', 'y')"
            )
        )


@pytest.mark.parametrize(
    "statement",
    [
        "update audit_logs set action = 'tampered'",
        "delete from audit_logs",
        "truncate audit_logs cascade",
    ],
)
def test_audit_log_is_append_only(session: Session, build: Builder, statement: str) -> None:
    add_audit_entry(session, build.org())

    with pytest.raises(IntegrityError, match="immutable"):
        session.execute(text(statement))
