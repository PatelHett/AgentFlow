"""Seam 1: server-side quota enforcement and metering (ADR-017)."""

import datetime as dt
from urllib.parse import parse_qs, urlparse

from billing_helpers import BillingOrg, RecordingDispatcher, seed_executions, start_run
from db_support import Builder
from fastapi.testclient import TestClient
from integration_helpers import callback
from sqlalchemy import text
from sqlalchemy.orm import Session


def test_free_plan_blocks_executions_over_the_monthly_limit(
    client: TestClient, session: Session, acme: BillingOrg, billing_dispatcher: RecordingDispatcher
) -> None:
    seed_executions(session, acme, 100)  # the free plan allows 100 executions per month

    response = start_run(client, acme)

    assert response.status_code == 402
    assert response.json() == {
        "detail": "plan limit reached: executions",
        "code": "quota_exceeded",
        "resource": "executions",
        "limit": 100,
        "used": 100,
        "plan": "free",
    }
    assert billing_dispatcher.started == []
    count = session.execute(
        text("select count(*) from workflow_executions where organization_id = :o"), {"o": acme.id}
    ).scalar_one()
    assert count == 100  # nothing was created for the refused run


def test_executions_below_the_limit_start_normally(
    client: TestClient, session: Session, acme: BillingOrg, billing_dispatcher: RecordingDispatcher
) -> None:
    seed_executions(session, acme, 99)

    assert start_run(client, acme).status_code == 201
    assert len(billing_dispatcher.started) == 1
    assert start_run(client, acme).status_code == 402


def test_last_months_executions_do_not_count(
    client: TestClient, session: Session, acme: BillingOrg
) -> None:
    last_month = dt.datetime.now(dt.UTC).replace(day=1) - dt.timedelta(days=2)
    seed_executions(session, acme, 100, created_at=last_month)

    assert start_run(client, acme).status_code == 201


def test_token_budget_blocks_new_runs_once_the_month_is_spent(
    client: TestClient, session: Session, acme: BillingOrg
) -> None:
    usage = '{"prompt_tokens": 60000, "completion_tokens": 39999, "llm_calls": 3}'
    seed_executions(session, acme, 1, step_details=usage)

    assert start_run(client, acme).status_code == 201  # 99,999 of 100,000 tokens used

    seed_executions(session, acme, 1, step_details='{"prompt_tokens": 1, "completion_tokens": 0}')
    blocked = start_run(client, acme)

    assert blocked.status_code == 402
    assert blocked.json()["resource"] == "tokens"
    assert (blocked.json()["limit"], blocked.json()["used"]) == (100_000, 100_000)


def test_concurrent_runs_are_limited_and_finished_runs_free_a_slot(
    client: TestClient, session: Session, acme: BillingOrg
) -> None:
    seed_executions(session, acme, 1, status="RUNNING")
    seed_executions(session, acme, 1, status="WAITING_APPROVAL")

    blocked = start_run(client, acme)

    assert blocked.status_code == 429
    assert blocked.json()["resource"] == "concurrent_executions"
    assert (blocked.json()["limit"], blocked.json()["used"]) == (2, 2)

    session.execute(
        text("update workflow_executions set status = 'COMPLETED' where status = 'RUNNING'")
    )
    assert start_run(client, acme).status_code == 201


def start_connect_for(client: TestClient, acme: BillingOrg) -> tuple[str, str]:
    response = client.post(connect_url(acme), headers=acme.headers["admin"])
    assert response.status_code == 200, response.text
    url: str = response.json()["authorization_url"]
    return url, parse_qs(urlparse(url).query)["state"][0]


def seed_connections(build: Builder, acme: BillingOrg, count: int, status: str = "active") -> None:
    user = build.user()
    for n in range(count):
        build.connection(acme.id, user, account=f"seed{n}-{status}@example.com", status=status)


def connect_url(acme: BillingOrg) -> str:
    return acme.url("/integrations/gmail/connect")


def test_integration_limit_blocks_connecting_another_account(
    client: TestClient, build: Builder, acme: BillingOrg
) -> None:
    seed_connections(build, acme, 2)

    response = client.post(connect_url(acme), headers=acme.headers["admin"])

    assert response.status_code == 402
    assert response.json()["resource"] == "integrations"
    assert (response.json()["limit"], response.json()["used"]) == (2, 2)


def test_revoked_connections_do_not_count_against_the_limit(
    client: TestClient, build: Builder, acme: BillingOrg
) -> None:
    seed_connections(build, acme, 1)
    seed_connections(build, acme, 3, status="revoked")

    assert client.post(connect_url(acme), headers=acme.headers["admin"]).status_code == 200


def test_the_limit_is_rechecked_when_the_authorization_completes(
    client: TestClient, build: Builder, acme: BillingOrg
) -> None:
    seed_connections(build, acme, 1)
    _, state = start_connect_for(client, acme)
    seed_connections(build, acme, 1, status="error")  # filled up while the user was at Google

    response = callback(client, state)

    assert response.status_code == 402
    assert response.json()["resource"] == "integrations"


BAD_USAGE = [
    '{"prompt_tokens": "12.5", "completion_tokens": "7"}',
    '{"prompt_tokens": "abc", "completion_tokens": null}',
    '{"prompt_tokens": {"nested": 1}, "completion_tokens": [1]}',
    '{"prompt_tokens": 1e400, "completion_tokens": -5}',
    '{"prompt_tokens": "99999999999999999999999999", "completion_tokens": ""}',
]


def test_malformed_stored_usage_does_not_break_usage_or_starting_runs(
    client: TestClient, session: Session, acme: BillingOrg
) -> None:
    for bad in BAD_USAGE:
        seed_executions(session, acme, 1, step_details=bad)
    seed_executions(session, acme, 1, step_details='{"prompt_tokens": 40, "completion_tokens": 2}')

    usage = client.get(acme.url("/usage"), headers=acme.headers["viewer"])
    daily = client.get(acme.url("/usage/daily"), headers=acme.headers["viewer"])
    started = start_run(client, acme)

    assert usage.status_code == 200, usage.text
    # whole numbers count (12.5 -> 12, "7" -> 7); garbage and negative values count as zero
    assert usage.json()["metrics"]["tokens"]["used"] == 12 + 7 + 42
    assert daily.status_code == 200, daily.text
    assert sum(day["tokens"] for day in daily.json()) == 12 + 7 + 42
    assert started.status_code == 201, started.text

