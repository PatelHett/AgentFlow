"""ADR-028 acceptance: size and payload rules, the per-webhook rate limit, quotas, dispatch."""

import asyncio
import json
from typing import Any

from db_support import FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from webhook_helpers import (
    HookOrg,
    RecordingDispatcher,
    count,
    create_webhook,
    deliver,
    finish_runs,
)

CAP = 262_144


def body_of_size(size: int) -> bytes:
    """A JSON object of exactly ``size`` bytes."""
    overhead = len(b'{"pad":""}')
    return b'{"pad":"' + b"x" * (size - overhead) + b'"}'


def executions(session: Session) -> int:
    return count(session, "select count(*) from workflow_executions")


def test_a_body_of_exactly_256_kib_is_accepted_and_one_byte_more_is_413(
    client: TestClient, hooks: HookOrg, real_time_clock: FakeClock, session: Session
) -> None:
    hook = create_webhook(client, hooks)

    exact = deliver(client, hook, body_of_size(CAP), clock=real_time_clock)
    real_time_clock.advance(seconds=1)
    over = deliver(client, hook, body_of_size(CAP + 1), clock=real_time_clock)

    assert exact.status_code == 202
    assert over.status_code == 413
    assert over.json() == {"detail": "payload too large", "code": "payload_too_large"}
    assert executions(session) == 1


def test_an_oversized_streamed_body_is_cut_off_without_reading_the_rest(
    client: TestClient, hooks: HookOrg, real_time_clock: FakeClock
) -> None:
    hook = create_webhook(client, hooks)
    chunk = b"x" * 16_384
    served = 0
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:  # an endless chunked body: no Content-Length
        nonlocal served
        served += len(chunk)
        return {"type": "http.request", "body": chunk, "more_body": True}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": f"/hooks/{hook['public_id']}",
        "raw_path": f"/hooks/{hook['public_id']}".encode(),
        "query_string": b"",
        "headers": [(b"content-type", b"application/json"), (b"transfer-encoding", b"chunked")],
        "client": ("203.0.113.7", 5000),
        "server": ("testserver", 80),
    }

    asyncio.run(client.app(scope, receive, send))  # type: ignore[arg-type]

    start = next(m for m in sent if m["type"] == "http.response.start")
    assert start["status"] == 413
    # Cut off at the cap (the 1 MiB request limit never came into play): nothing past it is read.
    assert CAP < served <= CAP + 2 * len(chunk)


def test_a_content_type_other_than_json_is_415(
    client: TestClient, hooks: HookOrg, real_time_clock: FakeClock, session: Session
) -> None:
    hook = create_webhook(client, hooks)

    for content_type in ("text/plain", "application/x-www-form-urlencoded", "application/xml"):
        response = deliver(
            client,
            hook,
            b'{"a":1}',
            clock=real_time_clock,
            headers={"Content-Type": content_type},
        )
        assert response.status_code == 415, content_type
        assert response.json()["code"] == "unsupported_media_type"
    real_time_clock.advance(seconds=1)
    charset = deliver(
        client,
        hook,
        b'{"a":1}',
        clock=real_time_clock,
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    assert charset.status_code == 202
    assert executions(session) == 1


def nested(depth: int) -> bytes:
    return b'{"a":' * (depth - 1) + b"1" + b"}" * (depth - 1)


def test_invalid_json_non_objects_depth_33_and_too_many_keys_are_400_with_no_execution(
    client: TestClient, hooks: HookOrg, real_time_clock: FakeClock, session: Session
) -> None:
    hook = create_webhook(client, hooks)
    many_keys = json.dumps({f"k{i}": 0 for i in range(10_001)}).encode()
    rejected = [
        b"{not json",
        b"",
        b"[1, 2]",
        b'"text"',
        b"null",
        b'{"a":1,"a":2}',  # duplicate key
        b'{"a":NaN}',
        b'{"a":"\\u0000"}',
        b"\xff\xfe",
        nested(33),
        many_keys,
    ]

    for body in rejected:
        real_time_clock.advance(seconds=1)
        response = deliver(client, hook, body, clock=real_time_clock)
        assert response.status_code == 400, body[:40]
        assert response.json() == {"detail": "invalid payload", "code": "invalid_payload"}

    assert executions(session) == 0
    assert count(session, "select count(*) from webhook_deliveries") == 0  # no claim consumed
    audited = count(
        session,
        "select count(*) from audit_logs where action = 'webhook.delivery_rejected' "
        "and organization_id = :o",
        o=hooks.id,
    )
    assert audited == len(rejected)
    # Depth 32 and exactly 10,000 keys are still fine.
    real_time_clock.advance(seconds=1)
    assert deliver(client, hook, nested(32), clock=real_time_clock).status_code == 202
    real_time_clock.advance(seconds=1)
    ok_keys = json.dumps({f"k{i}": 0 for i in range(10_000)}).encode()
    assert deliver(client, hook, ok_keys, clock=real_time_clock).status_code == 202


def test_the_61st_verified_request_in_a_minute_is_429_and_bad_signatures_do_not_count(
    client: TestClient, hooks: HookOrg, real_time_clock: FakeClock, session: Session
) -> None:
    hook = create_webhook(client, hooks)

    for _ in range(100):  # forged requests do not use up the real caller's budget
        forged = deliver(client, hook, b'{"i":0}', clock=real_time_clock, secret="afwh_" + "y" * 43)
        assert forged.status_code == 401
    accepted = []
    for i in range(60):
        accepted.append(deliver(client, hook, b'{"i":%d}' % i, clock=real_time_clock).status_code)
        finish_runs(session, hooks.id)  # the free plan allows two runs at once
    limited = deliver(client, hook, b'{"i":60}', clock=real_time_clock)

    assert accepted == [202] * 60
    assert limited.status_code == 429
    assert limited.json()["code"] == "rate_limited"
    assert int(limited.headers["retry-after"]) >= 1
    assert executions(session) == 60


def test_the_rate_limit_is_configurable_per_webhook(
    client: TestClient, hooks: HookOrg, real_time_clock: FakeClock, session: Session
) -> None:
    hook = create_webhook(client, hooks, rate_limit_per_minute=2)

    codes = []
    for i in range(3):
        codes.append(deliver(client, hook, b'{"i":%d}' % i, clock=real_time_clock).status_code)
        finish_runs(session, hooks.id)

    assert codes == [202, 202, 429]
    too_high = client.post(
        hooks.url(),
        headers=hooks.headers["admin"],
        json={"workflow_id": str(hooks.workflow), "name": "x", "rate_limit_per_minute": 601},
    )
    assert too_high.status_code == 422


def test_quota_refusals_create_no_row_and_no_dispatch_and_are_audited(
    client: TestClient,
    hooks: HookOrg,
    hook_dispatcher: RecordingDispatcher,
    real_time_clock: FakeClock,
    session: Session,
) -> None:
    hook = create_webhook(client, hooks)
    # The free plan allows two concurrent executions.
    for i in range(2):
        assert deliver(client, hook, b'{"i":%d}' % i, clock=real_time_clock).status_code == 202

    concurrent = deliver(client, hook, b'{"i":2}', clock=real_time_clock)

    assert concurrent.status_code == 429
    assert concurrent.json()["code"] == "quota_exceeded"
    assert concurrent.json()["resource"] == "concurrent_executions"
    # Finish the open runs, then exhaust the monthly allowance.
    session.execute(
        text(
            "update workflow_executions set status = 'COMPLETED', started_at = now(), "
            "finished_at = now() where organization_id = :o"
        ),
        {"o": hooks.id},
    )
    session.execute(
        text(
            "insert into workflow_executions (organization_id, workflow_id, workflow_version_id, "
            "trigger_type, temporal_workflow_id, status, started_at, finished_at) "
            "select :o, :w, :v, 'manual', 'seed-' || gen_random_uuid()::text, 'COMPLETED', "
            "now(), now() from generate_series(1, 1000)"
        ),
        {"o": hooks.id, "w": hooks.workflow, "v": hooks.version},
    )
    session.commit()  # a refused delivery rolls back its own transaction: keep the seed rows
    before = executions(session)
    started = len(hook_dispatcher.started)

    monthly = deliver(client, hook, b'{"i":3}', clock=real_time_clock)

    assert monthly.status_code == 402
    assert monthly.json()["code"] == "quota_exceeded"
    assert monthly.json()["resource"] == "executions"
    assert executions(session) == before and len(hook_dispatcher.started) == started
    rejected = (
        session.execute(
            text(
                "select details from audit_logs where action = 'webhook.delivery_rejected' "
                "and organization_id = :o order by created_at"
            ),
            {"o": hooks.id},
        )
        .scalars()
        .all()
    )
    assert [d["reason"] for d in rejected] == ["quota_exceeded", "quota_exceeded"]
    assert all(d["webhook_id"] == hook["id"] for d in rejected)
    assert count(session, "select count(*) from webhook_deliveries where execution_id is null") == 0


def test_the_26th_webhook_of_an_organization_is_402(client: TestClient, hooks: HookOrg) -> None:
    for i in range(25):
        create_webhook(client, hooks, name=f"hook-{i}")

    over = client.post(
        hooks.url(),
        headers=hooks.headers["admin"],
        json={"workflow_id": str(hooks.workflow), "name": "hook-25"},
    )

    assert over.status_code == 402
    assert over.json()["resource"] == "webhooks" and over.json()["limit"] == 25
    # Deleting one frees a slot; a disabled webhook still counts.
    first = client.get(hooks.url(), headers=hooks.headers["admin"]).json()[0]["id"]
    client.post(hooks.url(f"/{first}/disable"), headers=hooks.headers["admin"])
    assert (
        client.post(
            hooks.url(),
            headers=hooks.headers["admin"],
            json={"workflow_id": str(hooks.workflow), "name": "hook-25"},
        ).status_code
        == 402
    )
    assert client.delete(hooks.url(f"/{first}"), headers=hooks.headers["admin"]).status_code == 204
    assert (
        client.post(
            hooks.url(),
            headers=hooks.headers["admin"],
            json={"workflow_id": str(hooks.workflow), "name": "hook-25"},
        ).status_code
        == 201
    )


def test_a_dispatch_failure_records_a_failed_execution_and_answers_503(
    client: TestClient,
    hooks: HookOrg,
    hook_dispatcher: RecordingDispatcher,
    real_time_clock: FakeClock,
    session: Session,
) -> None:
    hook = create_webhook(client, hooks)
    hook_dispatcher.fail = True

    response = deliver(client, hook, b'{"a":1}', clock=real_time_clock)

    assert response.status_code == 503
    assert response.json()["code"] == "dispatch_failed"
    row = session.execute(
        text("select status, error from workflow_executions where organization_id = :o"),
        {"o": hooks.id},
    ).one()
    assert row.status == "FAILED" and row.error["type"] == "DispatchFailed"
    # The claim stays consumed: the same signed request cannot be replayed, even after recovery.
    hook_dispatcher.fail = False
    assert deliver(client, hook, b'{"a":1}', clock=real_time_clock).status_code == 401
