"""Role matrix for membership changes: Admins manage Editors and Viewers, never Admins/Owners.

Only an Owner may change an Admin's role, remove an Admin or grant Admin (by role change or by
invitation). Owners stay protected by the existing ownership rules.
"""

import pytest
from db_support import Builder
from fastapi.testclient import TestClient
from integration_helpers import Org, enroll


def members_url(org: Org, user_id: object = None) -> str:
    base = f"/organizations/{org.id}/members"
    return f"{base}/{user_id}" if user_id else base


def roles(client: TestClient, org: Org) -> dict[str, str]:
    body = client.get(members_url(org), headers=org.headers["owner"]).json()
    return {m["email"]: m["role"] for m in body}


# (actor, target's current role, new role or None to remove, expected status)
CHANGES = [
    ("admin", "admin", "viewer", 403),  # an Admin cannot demote another Admin
    ("admin", "admin", "editor", 403),
    ("admin", "admin", None, 403),  # ... or remove one
    ("admin", "editor", "admin", 403),  # ... or promote anyone to Admin
    ("admin", "viewer", "admin", 403),
    ("admin", "editor", "viewer", 204),  # Admins manage Editors and Viewers
    ("admin", "viewer", "editor", 204),
    ("admin", "editor", None, 204),
    ("admin", "viewer", None, 204),
    ("owner", "admin", "viewer", 204),  # an Owner may do all of it
    ("owner", "admin", None, 204),
    ("owner", "editor", "admin", 204),
    ("owner", "viewer", "admin", 204),
]


@pytest.mark.parametrize(("actor", "current", "new", "expected"), CHANGES)
def test_member_changes_follow_the_role_hierarchy(
    client: TestClient,
    build: Builder,
    build_org: Org,
    actor: str,
    current: str,
    new: str | None,
    expected: int,
) -> None:
    target = enroll(client, build, build_org.id, f"target-{current}@example.com", current)
    before = roles(client, build_org)

    if new is None:
        response = client.delete(members_url(build_org, target), headers=build_org.headers[actor])
    else:
        response = client.patch(
            members_url(build_org, target),
            headers=build_org.headers[actor],
            json={"role": new},
        )

    assert (response.status_code == 403) == (expected == 403), response.text
    assert expected == 403 or response.status_code < 300, response.text
    after = roles(client, build_org)
    email = f"target-{current}@example.com"
    if expected == 403:
        assert after == before  # nothing changed
    elif new is None:
        assert email not in after
    else:
        assert after[email] == new


def test_an_admin_cannot_demote_or_remove_themselves(
    client: TestClient, build_org: Org
) -> None:
    admin_id = build_org.user_ids["admin"]
    admin = build_org.headers["admin"]

    demote = client.patch(members_url(build_org, admin_id), headers=admin, json={"role": "viewer"})
    leave = client.delete(members_url(build_org, admin_id), headers=admin)

    assert (demote.status_code, leave.status_code) == (403, 403)


def test_an_admin_cannot_invite_a_new_admin_but_can_invite_editors_and_viewers(
    client: TestClient, build_org: Org
) -> None:
    admin = build_org.headers["admin"]
    url = f"/organizations/{build_org.id}/invitations"

    as_admin = client.post(url, headers=admin, json={"email": "a1@example.com", "role": "admin"})
    as_editor = client.post(url, headers=admin, json={"email": "e1@example.com", "role": "editor"})
    as_viewer = client.post(url, headers=admin, json={"email": "v1@example.com", "role": "viewer"})
    owner_grant = client.post(
        url, headers=build_org.headers["owner"], json={"email": "a2@example.com", "role": "admin"}
    )

    assert as_admin.status_code == 403
    assert (as_editor.status_code, as_viewer.status_code) == (201, 201)
    assert owner_grant.status_code == 201


def test_owners_cannot_be_demoted_or_removed_by_admins_or_other_non_owners(
    client: TestClient, build_org: Org
) -> None:
    owner_id = build_org.user_ids["owner"]
    for role in ("admin", "editor", "viewer"):
        headers = build_org.headers[role]
        demote = client.patch(
            members_url(build_org, owner_id), headers=headers, json={"role": "viewer"}
        )
        remove = client.delete(members_url(build_org, owner_id), headers=headers)
        assert (demote.status_code, remove.status_code) == (403, 403)
