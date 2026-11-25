"""Seam 3: plans, upgrades and downgrades (including a downgrade below current usage)."""

import datetime as dt

from auth_helpers import login_headers
from billing_helpers import (
    BillingOrg,
    deliver,
    event_body,
    json_of,
    seed_executions,
    start_run,
)
from db_support import Builder, FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.enums import PlanKey
from app.services.plans import PLANS


def usage(client: TestClient, org: BillingOrg) -> dict[str, object]:
    return json_of(client.get(org.url("/usage"), headers=org.headers["viewer"]))


def upgrade(client: TestClient, org: BillingOrg) -> None:
    assert deliver(client, event_body(org, plan="pro")).status_code == 200


def downgrade(client: TestClient, org: BillingOrg) -> None:
    body = event_body(org, "subscription.canceled", plan=None)
    assert deliver(client, body).status_code == 200


def test_the_free_and_paid_plans_are_defined_with_ascending_limits() -> None:
    free, pro = PLANS[PlanKey.FREE], PLANS[PlanKey.PRO]

    assert (free.monthly_price_usd, pro.monthly_price_usd) == (0, 49)
    assert free.max_executions_per_month < pro.max_executions_per_month
    assert free.max_tokens_per_month < pro.max_tokens_per_month
    assert free.max_integrations < pro.max_integrations
    assert free.max_concurrent_executions < pro.max_concurrent_executions
    assert set(PLANS) == set(PlanKey)


def test_an_upgrade_raises_the_limits_immediately(
    client: TestClient, session: Session, acme: BillingOrg
) -> None:
    seed_executions(session, acme, 100)
    assert start_run(client, acme).status_code == 402

    upgrade(client, acme)

    assert start_run(client, acme).status_code == 201
    body = usage(client, acme)
    assert body["plan"] == {"key": "pro", "name": "Pro"}
    assert body["metrics"]["executions"]["limit"] == 10_000  # type: ignore[index]


def test_downgrading_below_current_usage_blocks_new_work_but_keeps_all_data(
    client: TestClient, session: Session, build: Builder, acme: BillingOrg
) -> None:
    upgrade(client, acme)
    seed_executions(session, acme, 150)
    user = build.user()
    for n in range(5):
        build.connection(acme.id, user, account=f"acct{n}@example.com")

    downgrade(client, acme)

    body = usage(client, acme)
    assert body["plan"] == {"key": "free", "name": "Free"}
    assert body["over_limit"] is True
    assert body["metrics"]["executions"] == {  # type: ignore[index]
        "used": 150,
        "limit": 100,
        "remaining": 0,
        "at_limit": True,
    }
    blocked = start_run(client, acme)
    assert blocked.status_code == 402
    assert (blocked.json()["used"], blocked.json()["limit"]) == (150, 100)
    connect = client.post(acme.url("/integrations/gmail/connect"), headers=acme.headers["admin"])
    assert connect.status_code == 402
    # nothing was deleted, and the history stays readable
    runs = session.execute(
        text("select count(*) from workflow_executions where organization_id = :o"), {"o": acme.id}
    ).scalar_one()
    kept = session.execute(
        text("select count(*) from integration_connections where organization_id = :o"),
        {"o": acme.id},
    ).scalar_one()
    assert (runs, kept) == (150, 5)
    history = client.get(acme.url("/executions?limit=5"), headers=acme.headers["viewer"])
    assert history.status_code == 200
    assert len(history.json()["items"]) == 5


def test_an_over_limit_organization_recovers_when_usage_falls_back_under_the_limits(
    client: TestClient,
    session: Session,
    build: Builder,
    acme: BillingOrg,
    real_time_clock: FakeClock,
) -> None:
    upgrade(client, acme)
    seed_executions(session, acme, 150)
    downgrade(client, acme)
    assert start_run(client, acme).status_code == 402

    real_time_clock.now += dt.timedelta(days=32)  # the next billing month starts fresh
    acme.headers = {  # the old access tokens expired during the jump
        role: login_headers(client, f"{role}-acme@example.com") for role in acme.headers
    }

    assert usage(client, acme)["over_limit"] is False
    assert start_run(client, acme).status_code == 201


def test_a_downgrade_with_runs_in_flight_lets_them_finish_but_admits_no_new_ones(
    client: TestClient, session: Session, acme: BillingOrg
) -> None:
    upgrade(client, acme)
    seed_executions(session, acme, 5, status="RUNNING")

    downgrade(client, acme)

    blocked = start_run(client, acme)
    assert blocked.status_code == 429  # five running, the free plan allows two
    assert blocked.json()["resource"] == "concurrent_executions"
    running = session.execute(
        text("select count(*) from workflow_executions where status = 'RUNNING'")
    ).scalar_one()
    assert running == 5  # in-flight work is never cancelled by a plan change


def test_only_the_owner_can_start_a_checkout_or_cancel(
    client: TestClient, acme: BillingOrg
) -> None:
    for role in ("admin", "editor", "viewer"):
        headers = acme.headers[role]
        assert (
            client.post(
                acme.url("/billing/checkout"), headers=headers, json={"plan": "pro"}
            ).status_code
            == 403
        )
        assert client.post(acme.url("/billing/cancel"), headers=headers).status_code == 403

    checkout = client.post(
        acme.url("/billing/checkout"), headers=acme.headers["owner"], json={"plan": "pro"}
    )

    assert checkout.status_code == 200
    assert checkout.json()["checkout_url"].startswith("https://billing.mock.invalid/checkout")
    # starting a checkout does not change the plan: only the provider's webhook does
    assert usage(client, acme)["plan"] == {"key": "free", "name": "Free"}


def test_checkout_rejects_the_free_plan_and_unknown_plans_and_cancel_is_asynchronous(
    client: TestClient, acme: BillingOrg
) -> None:
    owner = acme.headers["owner"]

    free = client.post(acme.url("/billing/checkout"), headers=owner, json={"plan": "free"})
    unknown = client.post(acme.url("/billing/checkout"), headers=owner, json={"plan": "gold"})
    upgrade(client, acme)
    cancel = client.post(acme.url("/billing/cancel"), headers=owner)

    assert free.status_code == 409
    assert unknown.status_code == 422
    assert cancel.status_code == 202
    assert cancel.json() == {"status": "cancellation_requested"}
    assert usage(client, acme)["plan"] == {"key": "pro", "name": "Pro"}  # until the webhook
