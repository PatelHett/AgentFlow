"""Seam 3: a valid session plus a forged or foreign organization id reaches nothing."""

import uuid
from dataclasses import dataclass

import pytest
from auth_helpers import bearer, login, login_headers
from db_support import Builder
from fastapi.testclient import TestClient


@dataclass
class Tenant:
    org: uuid.UUID
    project: uuid.UUID
    workflow: uuid.UUID
    headers: dict[str, str]


def make_tenant(client: TestClient, build: Builder, name: str, role: str = "owner") -> Tenant:
    org = build.org()
    project = build.project(org)
    workflow = build.workflow(org, project, name=f"{name}-workflow")
    email = f"{name}@example.com"
    user_id = client.get("/auth/me", headers=bearer(login(client, email))).json()["user_id"]
    build.member(org, uuid.UUID(user_id), role)
    return Tenant(org, project, workflow, login_headers(client, email))


@pytest.fixture
def tenants(client: TestClient, build: Builder) -> tuple[Tenant, Tenant]:
    return make_tenant(client, build, "alpha"), make_tenant(client, build, "beta")


def test_listing_only_returns_the_callers_own_organization(
    client: TestClient, tenants: tuple[Tenant, Tenant]
) -> None:
    alpha, _beta = tenants

    names = [
        w["name"]
        for w in client.get(f"/organizations/{alpha.org}/workflows", headers=alpha.headers).json()
    ]

    assert names == ["alpha-workflow"]


def test_another_organizations_id_in_the_path_is_not_found(
    client: TestClient, tenants: tuple[Tenant, Tenant]
) -> None:
    alpha, beta = tenants

    responses = [
        client.get(f"/organizations/{beta.org}/workflows", headers=alpha.headers),
        client.get(f"/organizations/{beta.org}/workflows/{beta.workflow}", headers=alpha.headers),
        client.patch(
            f"/organizations/{beta.org}/workflows/{beta.workflow}",
            headers=alpha.headers,
            json={"name": "hijacked"},
        ),
        client.post(
            f"/organizations/{beta.org}/workflows",
            headers=alpha.headers,
            json={"project_id": str(beta.project), "name": "planted"},
        ),
        client.get(f"/organizations/{beta.org}/members", headers=alpha.headers),
        client.get(f"/organizations/{uuid.uuid4()}/workflows", headers=alpha.headers),
    ]

    assert [r.status_code for r in responses] == [404] * len(responses)


def test_a_foreign_workflow_id_under_the_callers_own_organization_is_not_found(
    client: TestClient, tenants: tuple[Tenant, Tenant]
) -> None:
    alpha, beta = tenants

    read = client.get(
        f"/organizations/{alpha.org}/workflows/{beta.workflow}", headers=alpha.headers
    )
    write = client.patch(
        f"/organizations/{alpha.org}/workflows/{beta.workflow}",
        headers=alpha.headers,
        json={"name": "hijacked"},
    )

    assert read.status_code == 404
    assert write.status_code == 404
    still = client.get(f"/organizations/{beta.org}/workflows/{beta.workflow}", headers=beta.headers)
    assert still.json()["name"] == "beta-workflow"


def test_a_foreign_project_id_cannot_be_used_to_create_a_workflow(
    client: TestClient, tenants: tuple[Tenant, Tenant]
) -> None:
    alpha, beta = tenants

    response = client.post(
        f"/organizations/{alpha.org}/workflows",
        headers=alpha.headers,
        json={"project_id": str(beta.project), "name": "cross-tenant"},
    )

    assert response.status_code == 404


def test_an_organization_id_in_the_body_is_never_trusted(
    client: TestClient, tenants: tuple[Tenant, Tenant]
) -> None:
    alpha, beta = tenants

    response = client.post(
        f"/organizations/{alpha.org}/workflows",
        headers=alpha.headers,
        json={
            "project_id": str(alpha.project),
            "name": "mine",
            "organization_id": str(beta.org),
        },
    )

    assert response.status_code == 201
    beta_names = [
        w["name"]
        for w in client.get(f"/organizations/{beta.org}/workflows", headers=beta.headers).json()
    ]
    assert beta_names == ["beta-workflow"]


def test_membership_changes_take_effect_on_the_next_request(
    client: TestClient, build: Builder
) -> None:
    owner = make_tenant(client, build, "boss")
    editor_email = "editor@example.com"
    editor_id = client.get("/auth/me", headers=login_headers(client, editor_email)).json()[
        "user_id"
    ]
    build.member(owner.org, uuid.UUID(editor_id), "editor")
    editor = login_headers(client, editor_email)
    url = f"/organizations/{owner.org}/workflows"
    assert client.get(url, headers=editor).status_code == 200

    client.patch(
        f"/organizations/{owner.org}/members/{editor_id}",
        headers=owner.headers,
        json={"role": "viewer"},
    )
    assert (
        client.patch(f"{url}/{owner.workflow}", headers=editor, json={"name": "x"}).status_code
        == 403
    )

    client.delete(f"/organizations/{owner.org}/members/{editor_id}", headers=owner.headers)
    assert client.get(url, headers=editor).status_code == 404
