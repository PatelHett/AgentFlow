"""ADR-028 acceptance: delivering a signed request (accept, authenticate, replay, limits)."""

import json

from db_support import FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from webhook_helpers import (  # noqa: F401
    HookOrg,
    RecordingDispatcher,
    create_webhook,
    deliver,
    hook_dispatcher,
    hooks,
)

BODY = b'{"order_id":"A-1001","total":42}'


def test_a_correctly_signed_request_starts_a_webhook_execution(
    client: TestClient,
    hooks: HookOrg,
    hook_dispatcher: RecordingDispatcher,
    real_time_clock: FakeClock,
    session: Session,
) -> None:
    hook = create_webhook(client, hooks)

    response = deliver(client, hook, BODY, clock=real_time_clock)

    assert response.status_code == 202, response.text
    assert response.json()["status"] == "PENDING"
    assert response.headers["x-trace-id"]
    row = session.execute(
        text(
            "select trigger_type, webhook_id, created_by_id, input, status "
            "from workflow_executions where id = :i"
        ),
        {"i": response.json()["execution_id"]},
    ).one()
    assert row.trigger_type == "webhook"
    assert str(row.webhook_id) == hook["id"]
    assert row.created_by_id is None
    assert row.input == json.loads(BODY)
    assert row.status == "PENDING"
    (request,) = hook_dispatcher.started
    assert request.trigger_type == "webhook"
    assert request.trigger_input == json.loads(BODY)
    assert str(request.execution_id) == response.json()["execution_id"]
