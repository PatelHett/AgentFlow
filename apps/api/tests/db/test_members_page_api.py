"""What the Members page needs from the API (members list with join dates, readable conflicts)."""

import datetime as dt

from db_support import Builder
from fastapi.testclient import TestClient
from integration_helpers import Org


def test_members_are_listed_with_the_date_they_joined(client: TestClient, build_org: Org) -> None:
    response = client.get(
        f"/organizations/{build_org.id}/members", headers=build_org.headers["viewer"]
    )

    assert response.status_code == 200, response.text
    members = response.json()
    assert members, "the organization has members"
    for member in members:
        joined = dt.datetime.fromisoformat(member["joined_at"])
        assert joined.tzinfo is not None


def test_demoting_the_last_owner_reports_a_readable_code(
    client: TestClient, build_org: Org
) -> None:
    owner_id = build_org.user_ids["owner"]
    response = client.patch(
        f"/organizations/{build_org.id}/members/{owner_id}",
        headers=build_org.headers["owner"],
        json={"role": "admin"},
    )

    assert response.status_code == 409
    assert response.json() == {
        "detail": "an organization must keep at least one owner",
        "code": "last_owner",
    }


def test_removing_the_last_owner_reports_a_readable_code(
    client: TestClient, build_org: Org
) -> None:
    owner_id = build_org.user_ids["owner"]
    response = client.delete(
        f"/organizations/{build_org.id}/members/{owner_id}", headers=build_org.headers["owner"]
    )

    assert response.status_code == 409
    assert response.json()["code"] == "last_owner"


def test_inviting_an_existing_member_reports_a_readable_code(
    client: TestClient, build: Builder, build_org: Org
) -> None:
    members = client.get(
        f"/organizations/{build_org.id}/members", headers=build_org.headers["owner"]
    ).json()
    response = client.post(
        f"/organizations/{build_org.id}/invitations",
        headers=build_org.headers["owner"],
        json={"email": members[0]["email"].upper(), "role": "viewer"},
    )

    assert response.status_code == 409
    assert response.json() == {"detail": "already a member", "code": "already_member"}


def test_other_conflicts_stay_generic(client: TestClient, build_org: Org) -> None:
    """Only conflicts that carry no private data get a specific message."""
    first = client.post(
        "/organizations", headers=build_org.headers["owner"], json={"name": "A", "slug": "dup-x"}
    )
    second = client.post(
        "/organizations", headers=build_org.headers["owner"], json={"name": "B", "slug": "dup-x"}
    )

    assert first.status_code == 201, first.text
    assert second.status_code == 409
    assert second.json() == {"detail": "conflict"}
