"""ADR-028 acceptance: idempotency keys are scoped to a webhook and kept for 24 hours."""

from db_support import FakeClock
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from webhook_helpers import (  # noqa: F401
    HookOrg,
    RecordingDispatcher,
    count,
    create_webhook,
    deliver,
    finish_runs,
    hook_dispatcher,
    hooks,
)

BODY = b'{"order_id":"A-1001"}'


def executions(session: Session) -> int:
    return count(session, "select count(*) from workflow_executions")


def test_the_same_key_and_body_returns_the_original_execution_without_a_second_run(
    client: TestClient,
    hooks: HookOrg,
    hook_dispatcher: RecordingDispatcher,
    real_time_clock: FakeClock,
    session: Session,
) -> None:
    hook = create_webhook(client, hooks)
    first = deliver(client, hook, BODY, clock=real_time_clock, idempotency_key="order-1001")
    real_time_clock.advance(seconds=5)  # a retry is signed afresh

    retry = deliver(client, hook, BODY, clock=real_time_clock, idempotency_key="order-1001")

    assert first.status_code == 202 and "idempotency-replayed" not in first.headers
    assert retry.status_code == 202
    assert retry.json()["execution_id"] == first.json()["execution_id"]
    assert retry.headers["idempotency-replayed"] == "true"
    assert executions(session) == 1 and len(hook_dispatcher.started) == 1


def test_the_same_key_with_a_different_body_is_409(
    client: TestClient, hooks: HookOrg, real_time_clock: FakeClock, session: Session
) -> None:
    hook = create_webhook(client, hooks)
    deliver(client, hook, BODY, clock=real_time_clock, idempotency_key="order-1001")
    real_time_clock.advance(seconds=5)

    conflict = deliver(
        client, hook, b'{"order_id":"A-9999"}', clock=real_time_clock, idempotency_key="order-1001"
    )

    assert conflict.status_code == 409
    assert conflict.json() == {"detail": "idempotency conflict", "code": "idempotency_conflict"}
    assert executions(session) == 1


def test_a_key_on_another_webhook_is_independent(
    client: TestClient, hooks: HookOrg, real_time_clock: FakeClock, session: Session
) -> None:
    one = create_webhook(client, hooks, name="one")
    two = create_webhook(client, hooks, name="two")

    first = deliver(client, one, BODY, clock=real_time_clock, idempotency_key="shared-key")
    second = deliver(client, two, BODY, clock=real_time_clock, idempotency_key="shared-key")

    assert first.status_code == second.status_code == 202
    assert first.json()["execution_id"] != second.json()["execution_id"]
    assert "idempotency-replayed" not in second.headers
    assert executions(session) == 2


def test_after_24_hours_the_key_can_be_used_again(
    client: TestClient, hooks: HookOrg, real_time_clock: FakeClock, session: Session
) -> None:
    hook = create_webhook(client, hooks)
    first = deliver(client, hook, BODY, clock=real_time_clock, idempotency_key="order-1001")
    finish_runs(session, hooks.id)

    real_time_clock.advance(hours=23, minutes=59)
    still = deliver(client, hook, BODY, clock=real_time_clock, idempotency_key="order-1001")
    real_time_clock.advance(minutes=2)
    later = deliver(client, hook, BODY, clock=real_time_clock, idempotency_key="order-1001")

    assert still.json()["execution_id"] == first.json()["execution_id"]
    assert later.status_code == 202
    assert later.json()["execution_id"] != first.json()["execution_id"]
    assert "idempotency-replayed" not in later.headers
    assert executions(session) == 2


def test_a_key_must_be_1_to_128_characters_of_the_allowed_set(
    client: TestClient, hooks: HookOrg, real_time_clock: FakeClock, session: Session
) -> None:
    hook = create_webhook(client, hooks)

    for bad in ("", "has space", "semi;colon", "k" * 129, "a/b", "a=b"):
        response = deliver(client, hook, BODY, clock=real_time_clock, idempotency_key=bad)
        assert response.status_code == 400, repr(bad)
        assert response.json()["code"] == "invalid_idempotency_key"
    good = deliver(client, hook, BODY, clock=real_time_clock, idempotency_key="a.b_c:d-" + "k" * 120)
    assert good.status_code == 202
    assert executions(session) == 1


def test_a_replayed_key_after_a_failed_dispatch_returns_that_failed_execution(
    client: TestClient,
    hooks: HookOrg,
    hook_dispatcher: RecordingDispatcher,
    real_time_clock: FakeClock,
    session: Session,
) -> None:
    hook = create_webhook(client, hooks)
    hook_dispatcher.fail = True
    failed = deliver(client, hook, BODY, clock=real_time_clock, idempotency_key="order-1001")
    hook_dispatcher.fail = False
    real_time_clock.advance(seconds=5)

    retry = deliver(client, hook, BODY, clock=real_time_clock, idempotency_key="order-1001")

    assert failed.status_code == 503
    assert retry.status_code == 202 and retry.headers["idempotency-replayed"] == "true"
    assert retry.json()["status"] == "FAILED"
    assert executions(session) == 1 and not hook_dispatcher.started
