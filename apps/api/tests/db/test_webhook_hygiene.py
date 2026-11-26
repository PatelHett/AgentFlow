"""ADR-028 acceptance: audit entries, observability and log hygiene; isolation of deliveries."""

import json
import logging
import uuid

import pytest
from db_support import Builder, FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from webhook_helpers import (
    HookOrg,
    RecordingDispatcher,
    add_workflow,
    create_webhook,
    deliver,
    finish_runs,
    make_hook_org,
)

MARKER = "PAYLOAD-MARKER-5f1c2d9e"
BODY = json.dumps({"customer": MARKER, "total": 42}).encode()


def audit_rows(session: Session, org: uuid.UUID) -> list[tuple[str, str | None, dict[str, object]]]:
    rows = session.execute(
        text(
            "select action, actor_type, details from audit_logs where organization_id = :o "
            "order by created_at, id"
        ),
        {"o": org},
    ).all()
    return [(r.action, r.actor_type, r.details or {}) for r in rows]


def test_management_actions_write_the_listed_audit_entries_without_secrets(
    client: TestClient, hooks: HookOrg, session: Session
) -> None:
    admin = hooks.headers["admin"]
    hook = create_webhook(client, hooks)
    rotated = client.post(
        hooks.url(f"/{hook['id']}/rotate"), headers=admin, json={"overlap_seconds": 60}
    ).json()
    client.post(hooks.url(f"/{hook['id']}/disable"), headers=admin)
    client.post(hooks.url(f"/{hook['id']}/enable"), headers=admin)
    client.delete(hooks.url(f"/{hook['id']}"), headers=admin)

    rows = [r for r in audit_rows(session, hooks.id) if r[0].startswith("webhook.")]

    assert [r[0] for r in rows] == [
        "webhook.created",
        "webhook.secret_rotated",
        "webhook.disabled",
        "webhook.enabled",
        "webhook.deleted",
    ]
    assert rows[0][2] == {
        "webhook_id": hook["id"],
        "workflow_id": str(hooks.workflow),
        "name": "orders",
    }
    assert rows[1][2] == {"webhook_id": hook["id"], "overlap_seconds": 60}
    everything = json.dumps(rows, default=str)
    assert hook["secret"] not in everything and rotated["secret"] not in everything


def test_an_accepted_delivery_is_audited_with_the_webhook_and_the_trace_id(
    client: TestClient,
    hooks: HookOrg,
    real_time_clock: FakeClock,
    hook_dispatcher: RecordingDispatcher,
    session: Session,
) -> None:
    hook = create_webhook(client, hooks)
    trace = "ab" * 16

    response = deliver(client, hook, BODY, clock=real_time_clock, headers={"X-Trace-Id": trace})

    assert response.status_code == 202 and response.headers["x-trace-id"] == trace
    started = [r for r in audit_rows(session, hooks.id) if r[0] == "execution.started"]
    assert started == [
        ("execution.started", "system", {"webhook_id": hook["id"], "trace_id": trace})
    ]
    (request,) = hook_dispatcher.started
    assert request.trace_id == trace
    stored = session.execute(
        text("select trace_id, created_by_id from workflow_executions where id = :i"),
        {"i": response.json()["execution_id"]},
    ).one()
    assert (stored.trace_id, stored.created_by_id) == (trace, None)
    last = session.execute(
        text("select last_delivery_at from webhooks where id = :i"), {"i": hook["id"]}
    ).scalar_one()
    assert last is not None


def test_unauthenticated_failures_write_no_audit_entry(
    client: TestClient, hooks: HookOrg, real_time_clock: FakeClock, session: Session
) -> None:
    hook = create_webhook(client, hooks)
    before = len(audit_rows(session, hooks.id))

    bad_signature = deliver(client, hook, BODY, clock=real_time_clock, secret="afwh_" + "q" * 43)
    unknown = deliver(client, {"public_id": "B" * 32, "secret": "x"}, BODY, clock=real_time_clock)
    wrong_type = deliver(
        client, hook, BODY, clock=real_time_clock, headers={"Content-Type": "text/plain"}
    )
    too_big = deliver(client, hook, b'{"a":"' + b"x" * 262_144 + b'"}', clock=real_time_clock)

    assert [r.status_code for r in (bad_signature, unknown, wrong_type, too_big)] == [
        401,
        404,
        415,
        413,
    ]
    assert len(audit_rows(session, hooks.id)) == before


def test_logs_audit_rows_and_error_bodies_never_contain_secrets_signatures_or_payloads(
    client: TestClient,
    hooks: HookOrg,
    real_time_clock: FakeClock,
    session: Session,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    hook = create_webhook(client, hooks)
    rotated = client.post(
        hooks.url(f"/{hook['id']}/rotate"), headers=hooks.headers["admin"], json={}
    ).json()
    bodies = []
    signatures = []

    def send(body: bytes, **kwargs: object) -> None:
        real_time_clock.advance(seconds=1)
        response = deliver(client, hook, body, clock=real_time_clock, **kwargs)  # type: ignore[arg-type]
        bodies.append(response.text)
        signatures.append(response.request.headers["x-agentflow-signature"])
        finish_runs(session, hooks.id)

    send(BODY)  # accepted
    send(BODY, idempotency_key="key-" + MARKER)  # accepted, with a key
    send(BODY, secret=rotated["secret"])  # accepted with the new secret
    send(BODY, secret="afwh_" + "w" * 43)  # forged
    send(json.dumps([MARKER]).encode())  # authenticated but invalid payload
    send(BODY + b" " * 300_000)  # over the size cap
    send(BODY, headers={"Content-Type": "text/plain"})

    logged = "\n".join(
        f"{r.name} {r.getMessage()} {getattr(r, 'fields', '')} {r.exc_text or ''}"
        for r in caplog.records
        if not r.name.startswith("httpx")  # the test client's own log, not the application's
    )
    audited = json.dumps(audit_rows(session, hooks.id), default=str)
    scanned = {"logs": logged, "audit": audited, "error bodies": "\n".join(bodies)}
    for needle in (hook["secret"], rotated["secret"], MARKER, *signatures):
        for where, haystack in scanned.items():
            assert needle not in haystack, f"{needle[:12]}... leaked into {where}"
    for secret in (hook["secret"], rotated["secret"]):
        for where, haystack in scanned.items():
            assert secret.removeprefix("afwh_") not in haystack, where
    assert hook["public_id"] not in logged  # a locator, but not logged at INFO or above


def test_a_webhook_can_only_start_its_own_workflow_in_its_own_organization(
    client: TestClient,
    hooks: HookOrg,
    build: Builder,
    real_time_clock: FakeClock,
    session: Session,
) -> None:
    other = make_hook_org(client, build, "other")
    mine = create_webhook(client, hooks)
    theirs = create_webhook(client, other, name="theirs")

    response = deliver(client, mine, BODY, clock=real_time_clock)
    finish_runs(session, hooks.id)
    real_time_clock.advance(seconds=1)
    crossed = deliver(client, mine, BODY, clock=real_time_clock, secret=theirs["secret"])

    assert response.status_code == 202 and crossed.status_code == 401
    started = session.execute(
        text("select organization_id, workflow_id, webhook_id from workflow_executions")
    ).all()
    assert [(r.organization_id, r.workflow_id, str(r.webhook_id)) for r in started] == [
        (hooks.id, hooks.workflow, mine["id"])
    ]
    # Pinning a version of someone else's workflow is refused at creation.
    _foreign_workflow, foreign_version = add_workflow(build, other.id)
    bad = client.post(
        hooks.url(),
        headers=hooks.headers["admin"],
        json={
            "workflow_id": str(hooks.workflow),
            "name": "pinned",
            "workflow_version_id": str(foreign_version),
        },
    )
    assert bad.status_code == 404
