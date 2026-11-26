"""ADR-028 acceptance: secret rotation with an overlap window; disabled and deleted webhooks."""

import datetime as dt
from typing import Any

from db_support import FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from webhook_helpers import (
    HookOrg,
    count,
    create_webhook,
    deliver,
    finish_runs,
)

BODY = b'{"order_id":"A-1001"}'


def rotate(
    client: TestClient,
    org: HookOrg,
    hook: dict[str, Any],
    **body: Any,  # noqa: ANN401
) -> dict[str, Any]:
    response = client.post(
        org.url(f"/{hook['id']}/rotate"), headers=org.headers["admin"], json=body
    )
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


def works(
    client: TestClient,
    org: HookOrg,
    hook: dict[str, Any],
    clock: FakeClock,
    session: Session,
    secret: str,
) -> bool:
    """Whether a delivery signed with ``secret`` is accepted now (each call is a fresh request)."""
    clock.advance(seconds=1)
    response = deliver(client, hook, BODY, clock=clock, secret=secret)
    finish_runs(session, org.id)
    assert response.status_code in (202, 401), response.text
    return response.status_code == 202


def test_the_new_secret_works_at_once_and_the_old_one_for_24_hours_by_default(
    client: TestClient, hooks: HookOrg, real_time_clock: FakeClock, session: Session
) -> None:
    hook = create_webhook(client, hooks)
    old = hook["secret"]
    rotated_at = real_time_clock.now

    rotated = rotate(client, hooks, hook)
    new = rotated["secret"]

    assert new != old and new.startswith("afwh_")
    viewed = client.get(hooks.url(f"/{hook['id']}"), headers=hooks.headers["viewer"]).json()
    assert "secret" not in viewed
    assert dt.datetime.fromisoformat(viewed["previous_valid_until"]) == rotated_at + dt.timedelta(
        hours=24
    )
    assert works(client, hooks, hook, real_time_clock, session, new)
    assert works(client, hooks, hook, real_time_clock, session, old)
    real_time_clock.advance(hours=23, minutes=58)
    assert works(client, hooks, hook, real_time_clock, session, old)
    real_time_clock.advance(minutes=3)  # 24 h 1 min after the rotation
    assert not works(client, hooks, hook, real_time_clock, session, old)
    assert works(client, hooks, hook, real_time_clock, session, new)


def test_rotating_with_no_overlap_revokes_the_old_secret_at_once(
    client: TestClient, hooks: HookOrg, real_time_clock: FakeClock, session: Session
) -> None:
    hook = create_webhook(client, hooks)
    old = hook["secret"]

    rotated = rotate(client, hooks, hook, overlap_seconds=0)

    assert rotated["previous_valid_until"] is None
    assert not works(client, hooks, hook, real_time_clock, session, old)
    assert works(client, hooks, hook, real_time_clock, session, rotated["secret"])
    previous = session.execute(
        text("select previous_encrypted_secret, previous_key_id from webhooks where id = :i"),
        {"i": hook["id"]},
    ).one()
    assert tuple(previous) == (None, None)


def test_a_second_rotation_drops_the_oldest_secret(
    client: TestClient, hooks: HookOrg, real_time_clock: FakeClock, session: Session
) -> None:
    hook = create_webhook(client, hooks)
    first = hook["secret"]
    second = rotate(client, hooks, hook)["secret"]
    third = rotate(client, hooks, hook)["secret"]

    assert not works(client, hooks, hook, real_time_clock, session, first)  # dropped at once
    assert works(client, hooks, hook, real_time_clock, session, second)  # now the previous one
    assert works(client, hooks, hook, real_time_clock, session, third)


def test_the_overlap_must_be_between_zero_and_seven_days(
    client: TestClient, hooks: HookOrg
) -> None:
    hook = create_webhook(client, hooks)
    url = hooks.url(f"/{hook['id']}/rotate")
    headers = hooks.headers["admin"]

    assert client.post(url, headers=headers, json={"overlap_seconds": -1}).status_code == 422
    assert client.post(url, headers=headers, json={"overlap_seconds": 604_801}).status_code == 422
    assert client.post(url, headers=headers, json={"overlap_seconds": 604_800}).status_code == 200
    assert client.post(url, headers=headers).status_code == 200  # no body: the 24 h default


def test_disabled_deleted_unknown_and_archived_webhooks_are_the_identical_404(
    client: TestClient, hooks: HookOrg, real_time_clock: FakeClock, session: Session
) -> None:
    admin = hooks.headers["admin"]
    disabled = create_webhook(client, hooks, name="disabled")
    deleted = create_webhook(client, hooks, name="deleted")
    archived = create_webhook(client, hooks, name="archived")
    client.post(hooks.url(f"/{disabled['id']}/disable"), headers=admin)
    assert client.delete(hooks.url(f"/{deleted['id']}"), headers=admin).status_code == 204
    session.execute(
        text("update workflows set archived_at = now() where id = :w"), {"w": hooks.workflow}
    )
    unknown = {"public_id": "A" * 32, "secret": "afwh_" + "z" * 43}

    answers = {}
    for name, hook in (
        ("disabled", disabled),
        ("deleted", deleted),
        ("archived", archived),
        ("unknown", unknown),
    ):
        response = deliver(client, hook, BODY, clock=real_time_clock)
        headers = {k: v for k, v in response.headers.items() if k != "x-trace-id"}
        answers[name] = (response.status_code, response.content, headers)

    assert {a[0] for a in answers.values()} == {404}
    assert len({repr(a) for a in answers.values()}) == 1, answers
    assert count(session, "select count(*) from workflow_executions") == 0


def test_re_enabling_a_webhook_restores_service_with_its_secrets(
    client: TestClient, hooks: HookOrg, real_time_clock: FakeClock, session: Session
) -> None:
    admin = hooks.headers["admin"]
    hook = create_webhook(client, hooks)
    rotated = rotate(client, hooks, hook)

    client.post(hooks.url(f"/{hook['id']}/disable"), headers=admin)
    real_time_clock.advance(seconds=1)
    down = deliver(client, hook, BODY, clock=real_time_clock, secret=rotated["secret"])
    assert down.status_code == 404

    enabled = client.post(hooks.url(f"/{hook['id']}/enable"), headers=admin)

    assert enabled.status_code == 200 and enabled.json()["enabled"] is True
    assert works(client, hooks, hook, real_time_clock, session, rotated["secret"])
    assert works(client, hooks, hook, real_time_clock, session, hook["secret"])  # unexpired overlap
