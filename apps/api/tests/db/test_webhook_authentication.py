"""ADR-028 acceptance: authentication is one generic 401; timestamps; replay is refused."""

import datetime as dt
from typing import Any

from db_support import FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from webhook_helpers import (  # noqa: F401
    HookOrg,
    RecordingDispatcher,
    count,
    create_webhook,
    deliver,
    hook_dispatcher,
    hooks,
    sign,
)

from app.api.dependencies import get_cipher
from app.core.config import Settings

BODY = b'{"order_id":"A-1001","total":42}'
DOC_SECRET = "afwh_0123456789abcdefghijklmnopqrstuvwxyzABCDEFG"
DOC_DIGEST = "53ae7cc4f6faf9ce22eedab5c23f69680fa379e797a24c87069c8c37a48f5fbf"


def seen(response: Any) -> tuple[int, bytes, dict[str, str]]:  # noqa: ANN401
    """Everything a caller can observe, minus the per-request trace id."""
    headers = {k: v for k, v in response.headers.items() if k != "x-trace-id"}
    return response.status_code, response.content, headers


def test_the_documented_worked_example_is_accepted_by_the_endpoint(
    client: TestClient,
    hooks: HookOrg,
    real_time_clock: FakeClock,
    session: Session,
    api_settings: Settings,
) -> None:
    hook = create_webhook(client, hooks)
    cipher = get_cipher(api_settings)
    assert cipher is not None
    sealed = cipher.encrypt_text(DOC_SECRET)
    session.execute(
        text("update webhooks set encrypted_secret = :c, encryption_key_id = :k where id = :i"),
        {"c": sealed.ciphertext, "k": sealed.key_id, "i": hook["id"]},
    )
    real_time_clock.now = dt.datetime.fromtimestamp(1764100000, dt.UTC)

    response = client.post(
        f"/hooks/{hook['public_id']}",
        content=BODY,
        headers={
            "Content-Type": "application/json",
            "X-AgentFlow-Timestamp": "1764100000",
            "X-AgentFlow-Signature": f"v1={DOC_DIGEST}",
        },
    )

    assert response.status_code == 202, response.text


def test_every_authentication_failure_is_the_identical_401(
    client: TestClient, hooks: HookOrg, real_time_clock: FakeClock, session: Session
) -> None:
    hook = create_webhook(client, hooks)
    now = int(real_time_clock.now.timestamp())
    good = sign(hook["secret"], now, BODY)

    def post(headers: dict[str, str], body: bytes = BODY) -> Any:  # noqa: ANN401
        return client.post(
            f"/hooks/{hook['public_id']}",
            content=body,
            headers={"Content-Type": "application/json", **headers},
        )

    ts = {"X-AgentFlow-Timestamp": str(now)}
    sig = {"X-AgentFlow-Signature": good}
    wrong_secret = {"X-AgentFlow-Signature": sign("afwh_" + "x" * 43, now, BODY)}
    attempts = {
        "tampered body": post({**ts, **sig}, BODY + b" "),
        "wrong secret": post({**ts, **wrong_secret}),
        "missing timestamp": post(sig),
        "missing signature": post(ts),
        "no headers": post({}),
        "malformed timestamp": post({"X-AgentFlow-Timestamp": "12ab", **sig}),
        "malformed signature": post({**ts, "X-AgentFlow-Signature": "v1=nothex"}),
        "wrong prefix": post({**ts, "X-AgentFlow-Signature": good.replace("v1=", "v2=")}),
        "stale": post(
            {
                "X-AgentFlow-Timestamp": str(now - 400),
                "X-AgentFlow-Signature": sign(hook["secret"], now - 400, BODY),
            }
        ),
    }

    outcomes = {name: seen(r) for name, r in attempts.items()}
    assert {o[0] for o in outcomes.values()} == {401}
    assert len({repr(o) for o in outcomes.values()}) == 1, outcomes
    assert attempts["no headers"].json() == {"detail": "unauthorized", "code": "unauthorized"}
    assert count(session, "select count(*) from workflow_executions") == 0


def test_timestamps_301_seconds_old_or_ahead_are_refused_and_299_are_accepted(
    client: TestClient, hooks: HookOrg, real_time_clock: FakeClock
) -> None:
    real_time_clock.now = real_time_clock.now.replace(microsecond=0)
    hook = create_webhook(client, hooks)

    results = {
        offset: deliver(
            client,
            hook,
            b'{"offset":%d}' % offset,  # a distinct body per attempt
            clock=real_time_clock,
            offset=offset,
        ).status_code
        for offset in (-301, 301, -299, 299)
    }

    assert results == {-301: 401, 301: 401, -299: 202, 299: 202}


def test_an_exact_replay_is_refused_and_the_original_execution_is_untouched(
    client: TestClient,
    hooks: HookOrg,
    hook_dispatcher: RecordingDispatcher,
    real_time_clock: FakeClock,
    session: Session,
) -> None:
    hook = create_webhook(client, hooks)
    now = int(real_time_clock.now.timestamp())
    headers = {
        "Content-Type": "application/json",
        "X-AgentFlow-Timestamp": str(now),
        "X-AgentFlow-Signature": sign(hook["secret"], now, BODY),
    }
    url = f"/hooks/{hook['public_id']}"

    first = client.post(url, content=BODY, headers=headers)
    second = client.post(url, content=BODY, headers=headers)

    assert first.status_code == 202
    unsigned = client.post(url, content=BODY, headers={"Content-Type": "application/json"})
    assert seen(second) == seen(unsigned)  # identical to any other 401
    assert second.status_code == 401
    assert count(session, "select count(*) from workflow_executions") == 1
    assert len(hook_dispatcher.started) == 1
    # A new signature (a new timestamp) is a new request.
    real_time_clock.advance(seconds=1)
    assert deliver(client, hook, BODY, clock=real_time_clock).status_code == 202
