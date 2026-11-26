"""Seam 2: billing webhooks: signature validation, forged/replayed events, idempotency."""

import asyncio
import time
import uuid
from collections.abc import MutableMapping
from typing import Any, cast

from billing_helpers import (
    WEBHOOK_URL,
    BillingOrg,
    deliver,
    event_body,
    json_of,
    signature,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.dependencies import get_settings


def plan_of(client: TestClient, org: BillingOrg) -> str:
    body = json_of(client.get(org.url("/billing"), headers=org.headers["owner"]))
    return str(body["plan"]["key"])


def recorded_events(session: Session, org: BillingOrg) -> int:
    return int(
        session.execute(
            text("select count(*) from billing_webhook_events where organization_id = :o"),
            {"o": org.id},
        ).scalar_one()
    )


def test_a_validly_signed_upgrade_event_changes_the_plan(
    client: TestClient, session: Session, acme: BillingOrg
) -> None:
    response = deliver(client, event_body(acme, plan="pro"))

    assert response.status_code == 200
    assert response.json() == {"status": "processed"}
    assert plan_of(client, acme) == "pro"
    assert recorded_events(session, acme) == 1


def test_an_event_signed_with_the_wrong_secret_is_rejected(
    client: TestClient, session: Session, acme: BillingOrg
) -> None:
    body = event_body(acme)

    response = deliver(client, body, signature(body, secret="not-the-webhook-secret"))

    assert response.status_code == 400
    assert response.json() == {"detail": "invalid webhook"}
    assert plan_of(client, acme) == "free"
    assert recorded_events(session, acme) == 0


def test_a_tampered_body_is_rejected(client: TestClient, acme: BillingOrg) -> None:
    genuine = event_body(acme, "subscription.canceled", plan=None, event_id="evt_t")
    header = signature(genuine)

    forged = event_body(acme, plan="pro", event_id="evt_t")

    assert deliver(client, forged, header).status_code == 400
    assert plan_of(client, acme) == "free"


def test_missing_or_malformed_signature_headers_are_rejected(
    client: TestClient, acme: BillingOrg
) -> None:
    body = event_body(acme)
    valid = signature(body)
    malformed = ["garbage", "t=abc,v1=00", valid.split(",")[0], "v1=" + valid.split("v1=")[1]]

    assert client.post(WEBHOOK_URL, content=body).status_code == 400
    for header in malformed:
        response = client.post(WEBHOOK_URL, content=body, headers={"X-Billing-Signature": header})
        assert response.status_code == 400, header
    assert plan_of(client, acme) == "free"


def test_stale_and_far_future_signatures_are_rejected_even_if_the_mac_is_right(
    client: TestClient, acme: BillingOrg
) -> None:
    body = event_body(acme)

    stale = signature(body, at=time.time() - 301)
    future = signature(body, at=time.time() + 301)
    fresh = signature(body, at=time.time() - 200)

    assert deliver(client, body, stale).status_code == 400
    assert deliver(client, body, future).status_code == 400
    assert plan_of(client, acme) == "free"
    assert deliver(client, body, fresh).status_code == 200  # inside the tolerance window


def test_a_duplicate_delivery_is_processed_once(
    client: TestClient, session: Session, acme: BillingOrg
) -> None:
    body = event_body(acme, plan="pro", event_id="evt_dup")

    first = deliver(client, body)
    second = deliver(client, body)

    assert first.json() == {"status": "processed"}
    assert second.status_code == 200
    assert second.json() == {"status": "duplicate"}
    assert recorded_events(session, acme) == 1


def test_a_replayed_old_event_cannot_undo_a_later_change(
    client: TestClient, acme: BillingOrg
) -> None:
    upgrade = event_body(acme, plan="pro", event_id="evt_up")
    cancel = event_body(acme, "subscription.canceled", plan=None, event_id="evt_cancel")
    assert deliver(client, upgrade).status_code == 200
    assert deliver(client, cancel).status_code == 200
    assert plan_of(client, acme) == "free"

    replay = deliver(client, upgrade)  # an attacker (or a retrying provider) resends the upgrade

    assert replay.json() == {"status": "duplicate"}
    assert plan_of(client, acme) == "free"


def test_the_webhook_is_refused_while_no_secret_is_configured(
    client: TestClient, acme: BillingOrg
) -> None:
    app = cast(FastAPI, client.app)
    settings = app.dependency_overrides[get_settings]()
    unconfigured = settings.model_copy(update={"billing_webhook_secret": None})
    app.dependency_overrides[get_settings] = lambda: unconfigured

    response = deliver(client, event_body(acme))

    assert response.status_code == 503
    assert plan_of(client, acme) == "free"


def test_events_for_unknown_organizations_types_and_plans(
    client: TestClient, session: Session, acme: BillingOrg
) -> None:
    unknown_org = deliver(client, event_body(uuid.uuid4()))
    unknown_type = deliver(client, event_body(acme, "invoice.created", plan=None))
    unknown_plan = deliver(client, event_body(acme, plan="platinum"))
    not_json = deliver(client, b"{not json")

    assert unknown_org.json() == {"status": "ignored"}
    assert unknown_type.json() == {"status": "ignored"}
    assert unknown_plan.status_code == 400
    assert not_json.status_code == 400
    assert plan_of(client, acme) == "free"
    assert recorded_events(session, acme) == 1  # only the (ignored) known-org event


def event_outcome(session: Session, event_id: str) -> str:
    return str(
        session.execute(
            text("select outcome from billing_webhook_events where event_id = :e"), {"e": event_id}
        ).scalar_one()
    )


def test_a_delayed_older_event_cannot_overwrite_a_newer_plan(
    client: TestClient, session: Session, acme: BillingOrg
) -> None:
    now = time.time()
    upgrade = event_body(acme, plan="pro", event_id="evt_up", created=now - 100)
    cancel = event_body(
        acme, "subscription.canceled", plan=None, event_id="evt_cancel", created=now - 50
    )
    assert deliver(client, upgrade).json() == {"status": "processed"}
    assert deliver(client, cancel).json() == {"status": "processed"}
    assert plan_of(client, acme) == "free"

    # The provider's delayed delivery of an event from *before* the cancel: new id, fresh signature.
    stale = event_body(acme, plan="pro", event_id="evt_late_pro", created=now - 80)
    response = deliver(client, stale)

    assert response.status_code == 200
    assert response.json() == {"status": "ignored"}
    assert plan_of(client, acme) == "free"
    assert event_outcome(session, "evt_late_pro") == "stale"
    assert event_outcome(session, "evt_cancel") == "processed"


def test_events_in_order_keep_applying_and_a_newer_event_wins(
    client: TestClient, acme: BillingOrg
) -> None:
    now = time.time()
    assert deliver(client, event_body(acme, plan="pro", created=now - 30)).status_code == 200
    cancel = event_body(acme, "subscription.canceled", plan=None, created=now - 20)
    assert deliver(client, cancel).status_code == 200

    assert deliver(client, event_body(acme, plan="pro", created=now - 10)).status_code == 200

    assert plan_of(client, acme) == "pro"


def test_events_without_a_sane_event_time_are_rejected(
    client: TestClient, acme: BillingOrg
) -> None:
    no_time = event_body(acme).replace(b'"created"', b'"created_x"')
    far_future = event_body(acme, created=time.time() + 86_400)

    assert deliver(client, no_time).status_code == 400
    assert deliver(client, far_future).status_code == 400
    assert plan_of(client, acme) == "free"


def _post_through_asgi(
    client: TestClient, headers: list[tuple[bytes, bytes]], chunks: int, chunk_size: int
) -> tuple[int, int]:
    """POST straight to the ASGI app with a body served chunk by chunk; returns the response
    status and how many body chunks the application actually asked for."""
    app = cast(FastAPI, client.app)
    served = 0
    messages: list[MutableMapping[str, Any]] = []

    async def receive() -> dict[str, Any]:
        nonlocal served
        if served >= chunks:
            return {"type": "http.request", "body": b"", "more_body": False}
        served += 1
        return {"type": "http.request", "body": b"x" * chunk_size, "more_body": True}

    async def send(message: MutableMapping[str, Any]) -> None:
        messages.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": WEBHOOK_URL,
        "raw_path": WEBHOOK_URL.encode(),
        "query_string": b"",
        "headers": [(b"host", b"testserver"), *headers],
        "client": ("127.0.0.1", 1),
        "server": ("testserver", 80),
    }
    asyncio.run(app(scope, receive, send))
    status = next(m["status"] for m in messages if m["type"] == "http.response.start")
    return int(status), served


def test_an_oversized_body_is_refused_with_413_without_reading_it(
    client: TestClient, acme: BillingOrg
) -> None:
    declared = [(b"content-length", str(50 * 1024 * 1024).encode())]

    status, read = _post_through_asgi(client, declared, chunks=800, chunk_size=64 * 1024)

    assert status == 413
    assert read == 0  # the declared length alone decided it


def test_a_streamed_body_without_a_length_is_cut_off_at_the_cap(
    client: TestClient, acme: BillingOrg
) -> None:
    status, read = _post_through_asgi(client, [], chunks=800, chunk_size=64 * 1024)

    assert status == 413
    assert read <= 3  # 64 KB cap: stopped after the first chunks, not after 50 MB


def test_a_body_at_the_cap_is_still_read_and_judged_on_its_signature(
    client: TestClient, acme: BillingOrg
) -> None:
    body = event_body(acme, plan="pro").ljust(64 * 1024, b" ")

    assert deliver(client, body).status_code == 200
