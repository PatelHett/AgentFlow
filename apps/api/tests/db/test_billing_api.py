"""Seam 4: usage and billing endpoints: authenticated, role-checked, organization-isolated."""

import pytest
from billing_helpers import BillingOrg, json_of, make_billing_org, seed_executions
from db_support import Builder
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session


def test_a_viewer_sees_the_organizations_usage_against_its_plan_limits(
    client: TestClient, session: Session, acme: BillingOrg
) -> None:
    seed_executions(
        session, acme, 3, step_details='{"prompt_tokens": 700, "completion_tokens": 50}'
    )
    seed_executions(session, acme, 1, status="RUNNING")

    response = client.get(acme.url("/usage"), headers=acme.headers["viewer"])

    assert response.status_code == 200
    body = json_of(response)
    assert body["plan"] == {"key": "free", "name": "Free"}
    assert body["over_limit"] is False
    assert body["metrics"] == {
        "executions": {"used": 4, "limit": 100, "remaining": 96, "at_limit": False},
        "tokens": {"used": 2250, "limit": 100_000, "remaining": 97_750, "at_limit": False},
        "concurrent_executions": {"used": 1, "limit": 2, "remaining": 1, "at_limit": False},
        "integrations": {"used": 0, "limit": 2, "remaining": 2, "at_limit": False},
    }
    assert body["period"]["start"] < body["period"]["end"]


def test_usage_is_counted_per_organization(
    client: TestClient, session: Session, build: Builder, acme: BillingOrg
) -> None:
    other = make_billing_org(client, build, "other")
    seed_executions(session, other, 5)

    body = json_of(client.get(acme.url("/usage"), headers=acme.headers["owner"]))

    assert body["metrics"]["executions"]["used"] == 0


def test_daily_usage_groups_executions_and_tokens_by_day(
    client: TestClient, session: Session, acme: BillingOrg
) -> None:
    seed_executions(session, acme, 2, step_details='{"prompt_tokens": 10, "completion_tokens": 5}')

    response = client.get(acme.url("/usage/daily"), headers=acme.headers["editor"])

    assert response.status_code == 200
    [today] = response.json()
    assert (today["executions"], today["tokens"]) == (2, 30)
    assert len(today["date"]) == 10


def test_another_organizations_member_gets_404_for_usage_and_billing(
    client: TestClient, build: Builder, acme: BillingOrg
) -> None:
    other = make_billing_org(client, build, "other")

    for path in ("/usage", "/usage/daily", "/billing"):
        response = client.get(acme.url(path), headers=other.headers["owner"])
        assert response.status_code == 404, path
        assert response.json() == {"detail": "not found"}


def test_usage_and_billing_require_authentication(client: TestClient, acme: BillingOrg) -> None:
    for path in ("/usage", "/usage/daily", "/billing"):
        assert client.get(acme.url(path)).status_code == 401


@pytest.mark.parametrize(
    ("role", "may_see_billing"),
    [("owner", True), ("admin", True), ("editor", False), ("viewer", False)],
)
def test_only_admins_and_owners_see_billing_but_every_member_sees_usage(
    client: TestClient, acme: BillingOrg, role: str, may_see_billing: bool
) -> None:
    assert client.get(acme.url("/usage"), headers=acme.headers[role]).status_code == 200

    response = client.get(acme.url("/billing"), headers=acme.headers[role])

    assert response.status_code == (200 if may_see_billing else 403)


def test_billing_lists_the_current_plan_and_the_plans_on_offer(
    client: TestClient, acme: BillingOrg
) -> None:
    body = json_of(client.get(acme.url("/billing"), headers=acme.headers["admin"]))

    assert body["plan"]["key"] == "free"
    assert body["provider"] == "mock"
    assert [p["key"] for p in body["available_plans"]] == ["free", "pro"]
    pro = body["available_plans"][1]
    assert pro["monthly_price_usd"] == 49
    assert pro["limits"] == {
        "executions_per_month": 10_000,
        "tokens_per_month": 5_000_000,
        "integrations": 20,
        "concurrent_executions": 20,
    }
    assert "provider_customer_id" not in body
