"""Seam 2: role authorization, Owner/Admin/Editor/Viewer against every protected action."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass

import pytest
from auth_helpers import bearer, login, login_headers
from db_support import Builder
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from httpx2 import Response

from app.api.dependencies import get_principal
from app.main import create_app

ROLES = ("owner", "admin", "editor", "viewer")


@dataclass
class World:
    org: uuid.UUID
    project: uuid.UUID
    workflow: uuid.UUID
    headers: dict[str, dict[str, str]]  # role -> auth headers
    user_ids: dict[str, str]  # role -> user id
    target: str  # a second viewer that membership actions are aimed at

    def base(self) -> str:
        return f"/organizations/{self.org}"


def enroll(client: TestClient, build: Builder, org: uuid.UUID, email: str, role: str) -> str:
    tokens = login(client, email)
    user_id: str = client.get("/auth/me", headers=bearer(tokens)).json()["user_id"]
    build.member(org, uuid.UUID(user_id), role)
    return user_id


@pytest.fixture
def world(client: TestClient, build: Builder) -> World:
    org, workflow = build.org(), None
    project = build.project(org)
    workflow = build.workflow(org, project)
    user_ids = {role: enroll(client, build, org, f"{role}@example.com", role) for role in ROLES}
    target = enroll(client, build, org, "target@example.com", "viewer")
    headers = {role: login_headers(client, f"{role}@example.com") for role in ROLES}
    return World(org, project, workflow, headers, user_ids, target)


Action = Callable[[TestClient, World, dict[str, str]], Response]

ACTIONS: dict[str, tuple[Action, set[str]]] = {
    "list workflows": (
        lambda c, w, h: c.get(f"{w.base()}/workflows", headers=h),
        {"owner", "admin", "editor", "viewer"},
    ),
    "get workflow": (
        lambda c, w, h: c.get(f"{w.base()}/workflows/{w.workflow}", headers=h),
        {"owner", "admin", "editor", "viewer"},
    ),
    "list projects": (
        lambda c, w, h: c.get(f"{w.base()}/projects", headers=h),
        {"owner", "admin", "editor", "viewer"},
    ),
    "list members": (
        lambda c, w, h: c.get(f"{w.base()}/members", headers=h),
        {"owner", "admin", "editor", "viewer"},
    ),
    "create workflow": (
        lambda c, w, h: c.post(
            f"{w.base()}/workflows", headers=h, json={"project_id": str(w.project), "name": "new"}
        ),
        {"owner", "admin", "editor"},
    ),
    "update workflow": (
        lambda c, w, h: c.patch(
            f"{w.base()}/workflows/{w.workflow}", headers=h, json={"name": "renamed"}
        ),
        {"owner", "admin", "editor"},
    ),
    "create project": (
        lambda c, w, h: c.post(f"{w.base()}/projects", headers=h, json={"name": "p2"}),
        {"owner", "admin", "editor"},
    ),
    "change member role": (
        lambda c, w, h: c.patch(
            f"{w.base()}/members/{w.target}", headers=h, json={"role": "editor"}
        ),
        {"owner", "admin"},
    ),
    "remove member": (
        lambda c, w, h: c.delete(f"{w.base()}/members/{w.target}", headers=h),
        {"owner", "admin"},
    ),
    "create invitation": (
        lambda c, w, h: c.post(
            f"{w.base()}/invitations",
            headers=h,
            json={"email": "new@example.com", "role": "viewer"},
        ),
        {"owner", "admin"},
    ),
    "list invitations": (
        lambda c, w, h: c.get(f"{w.base()}/invitations", headers=h),
        {"owner", "admin"},
    ),
}


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("action", ACTIONS)
def test_role_matrix(client: TestClient, world: World, action: str, role: str) -> None:
    perform, allowed_roles = ACTIONS[action]

    response = perform(client, world, world.headers[role])

    if role in allowed_roles:
        assert response.status_code < 300, f"{role} should be allowed to {action}"
    else:
        assert response.status_code == 403, f"{role} must be denied {action}"


def test_viewers_cannot_modify_workflows_and_nothing_changes(
    client: TestClient, world: World
) -> None:
    viewer = world.headers["viewer"]

    client.patch(f"{world.base()}/workflows/{world.workflow}", headers=viewer, json={"name": "x"})
    client.post(
        f"{world.base()}/workflows",
        headers=viewer,
        json={"project_id": str(world.project), "name": "y"},
    )

    names = [w["name"] for w in client.get(f"{world.base()}/workflows", headers=viewer).json()]
    assert len(names) == 1
    assert "x" not in names


def test_editors_cannot_manage_membership(client: TestClient, world: World) -> None:
    editor = world.headers["editor"]

    promote = client.patch(
        f"{world.base()}/members/{world.target}", headers=editor, json={"role": "owner"}
    )
    invite = client.post(
        f"{world.base()}/invitations",
        headers=editor,
        json={"email": "z@example.com", "role": "admin"},
    )

    assert promote.status_code == 403
    assert invite.status_code == 403


def test_admins_cannot_grant_or_touch_the_owner_role(client: TestClient, world: World) -> None:
    admin = world.headers["admin"]
    owner_id = world.user_ids["owner"]

    grant = client.patch(
        f"{world.base()}/members/{world.target}", headers=admin, json={"role": "owner"}
    )
    demote_owner = client.patch(
        f"{world.base()}/members/{owner_id}", headers=admin, json={"role": "viewer"}
    )
    remove_owner = client.delete(f"{world.base()}/members/{owner_id}", headers=admin)
    invite_owner = client.post(
        f"{world.base()}/invitations",
        headers=admin,
        json={"email": "o@example.com", "role": "owner"},
    )

    assert grant.status_code == 403
    assert demote_owner.status_code == 403
    assert remove_owner.status_code == 403
    assert invite_owner.status_code == 422


def test_the_last_owner_cannot_be_removed_or_demoted(client: TestClient, world: World) -> None:
    owner = world.headers["owner"]
    owner_id = world.user_ids["owner"]

    demote = client.patch(
        f"{world.base()}/members/{owner_id}", headers=owner, json={"role": "admin"}
    )
    remove = client.delete(f"{world.base()}/members/{owner_id}", headers=owner)

    assert demote.status_code == 409
    assert remove.status_code == 409


def test_creating_an_organization_makes_the_creator_its_owner(client: TestClient) -> None:
    headers = login_headers(client, "founder@example.com")

    created = client.post("/organizations", headers=headers, json={"name": "Acme", "slug": "acme"})
    org_id = created.json()["id"]
    members = client.get(f"/organizations/{org_id}/members", headers=headers).json()

    assert created.status_code == 201
    assert [(m["email"], m["role"]) for m in members] == [("founder@example.com", "owner")]


def test_every_route_except_the_public_ones_requires_authentication() -> None:
    # The OAuth callback is a browser redirect without a bearer token: it is authenticated by the
    # single-use `state` it carries (ADR-013).
    # The execution event stream is authenticated by a short-lived stream token (or a bearer
    # token) checked inside the handler, because a browser's EventSource cannot send headers
    # (ADR-016); its tests are in test_execution_observability.py.
    stream = "/organizations/{organization_id}/executions/{execution_id}/stream"
    public = {
        "/health",
        "/auth/login",
        "/auth/refresh",
        "/integrations/{provider}/callback",
        # Billing webhooks are authenticated by their HMAC signature (ADR-017).
        "/billing/webhooks/{provider}",
        # Incoming webhook triggers are authenticated by the request signature (ADR-028).
        "/hooks/{public_id}",
        stream,
    }
    app = create_app()

    unprotected = []
    for route in app.routes:
        if not isinstance(route, APIRoute) or route.path in public:
            continue
        calls = {d.call for d in _walk(route.dependant)}
        if get_principal not in calls:
            unprotected.append(route.path)

    assert unprotected == []


def _walk(dependant: object) -> list:  # type: ignore[type-arg]
    found = [dependant]
    for sub in dependant.dependencies:  # type: ignore[attr-defined]
        found.extend(_walk(sub))
    return found
