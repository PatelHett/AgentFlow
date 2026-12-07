"""Seam 4 (ADR-006): saving a workflow version and loading it back through the HTTP API.

The definition that goes in must come back identical and must match the canonical ADR-005 schema;
roles follow ADR-004 (Editor+ writes, Viewer reads) and every query is organization-scoped.
"""

import copy
import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from auth_helpers import bearer, login, login_headers
from db_support import Builder
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from workflow_schema import WorkflowGraph

FIXTURES = Path(__file__).resolve().parents[4] / "packages/workflow-schema/fixtures"


def fixture(name: str) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((FIXTURES / name).read_text())
    return loaded


@dataclass
class World:
    org: uuid.UUID
    workflow: uuid.UUID
    other_org: uuid.UUID
    other_workflow: uuid.UUID
    editor: dict[str, str]
    viewer: dict[str, str]
    outsider: dict[str, str]

    def url(self, suffix: str = "", workflow: uuid.UUID | None = None) -> str:
        return f"/organizations/{self.org}/workflows/{workflow or self.workflow}{suffix}"


def enroll(client: TestClient, build: Builder, org: uuid.UUID, email: str, role: str) -> None:
    user_id = client.get("/auth/me", headers=bearer(login(client, email))).json()["user_id"]
    build.member(org, uuid.UUID(user_id), role)


@pytest.fixture
def world(client: TestClient, build: Builder) -> World:
    org, other = build.org(), build.org()
    workflow = build.workflow(org, build.project(org))
    other_workflow = build.workflow(other, build.project(other))
    enroll(client, build, org, "editor@example.com", "editor")
    enroll(client, build, org, "viewer@example.com", "viewer")
    enroll(client, build, other, "outsider@example.com", "owner")
    return World(
        org,
        workflow,
        other,
        other_workflow,
        login_headers(client, "editor@example.com"),
        login_headers(client, "viewer@example.com"),
        login_headers(client, "outsider@example.com"),
    )


def test_a_saved_version_loads_back_identical_and_matches_the_canonical_schema(
    client: TestClient, world: World
) -> None:
    graph = fixture("valid/all-node-types.json")

    saved = client.post(world.url("/versions"), json={"definition": graph}, headers=world.editor)
    assert saved.status_code == 201, saved.text
    assert saved.json()["version_number"] == 1

    latest = client.get(world.url("/versions/latest"), headers=world.viewer)
    assert latest.status_code == 200
    body = latest.json()
    assert body["version_number"] == 1
    assert body["definition"] == graph
    WorkflowGraph.model_validate(body["definition"])  # the stored graph is canonical


def test_each_save_creates_the_next_immutable_version_and_latest_is_the_newest(
    client: TestClient, world: World
) -> None:
    first = fixture("valid/linear.json")
    second = copy.deepcopy(first)
    second["nodes"][0]["metadata"]["label"] = "Renamed"

    client.post(world.url("/versions"), json={"definition": first}, headers=world.editor)
    saved = client.post(world.url("/versions"), json={"definition": second}, headers=world.editor)

    assert saved.json()["version_number"] == 2
    listing = client.get(world.url("/versions"), headers=world.viewer).json()
    assert [v["version_number"] for v in listing] == [1, 2]
    assert "definition" not in listing[0]
    latest = client.get(world.url("/versions/latest"), headers=world.viewer).json()
    assert latest["definition"]["nodes"][0]["metadata"]["label"] == "Renamed"
    old = client.get(world.url("/versions/1"), headers=world.viewer).json()
    assert old["definition"] == first


def test_a_workflow_without_versions_has_no_latest(client: TestClient, world: World) -> None:
    assert client.get(world.url("/versions/latest"), headers=world.viewer).status_code == 404
    assert client.get(world.url("/versions"), headers=world.viewer).json() == []


def test_an_empty_draft_is_saved_so_work_in_progress_is_not_lost(
    client: TestClient, world: World
) -> None:
    draft = {"schema_version": "1.0", "nodes": [], "edges": []}

    saved = client.post(world.url("/versions"), json={"definition": draft}, headers=world.editor)

    assert saved.status_code == 201


@pytest.mark.parametrize(
    "name",
    ["invalid/semantic/cycle.json", "invalid/structural/unknown-node-type.json"],
)
def test_a_definition_that_violates_the_canonical_schema_is_rejected_and_not_stored(
    client: TestClient, world: World, session: Session, name: str
) -> None:
    response = client.post(
        world.url("/versions"), json={"definition": fixture(name)}, headers=world.editor
    )

    assert response.status_code == 422
    count = session.execute(text("select count(*) from workflow_versions")).scalar_one()
    assert count == 0


def test_viewers_can_read_but_not_save(client: TestClient, world: World) -> None:
    graph = fixture("valid/linear.json")

    denied = client.post(world.url("/versions"), json={"definition": graph}, headers=world.viewer)

    assert denied.status_code == 403
    assert client.get(world.url("/versions"), headers=world.viewer).status_code == 200


def test_versions_of_another_organization_are_invisible_and_unwritable(
    client: TestClient, world: World
) -> None:
    graph = fixture("valid/linear.json")
    # An editor of org A addressing org B's workflow through org A's path.
    cross = world.url("/versions", world.other_workflow)
    assert client.get(cross, headers=world.editor).status_code == 404
    assert client.get(cross + "/latest", headers=world.editor).status_code == 404
    assert client.post(cross, json={"definition": graph}, headers=world.editor).status_code == 404
    # A non-member addressing org A directly.
    assert client.get(world.url("/versions"), headers=world.outsider).status_code == 404


def test_version_endpoints_require_authentication(client: TestClient, world: World) -> None:
    assert client.get(world.url("/versions")).status_code == 401
    assert client.post(world.url("/versions"), json={"definition": {}}).status_code == 401
    assert client.post(world.url("/validate"), json={"definition": {}}).status_code == 401


def test_validate_runs_the_validation_engine_on_the_posted_definition(
    client: TestClient, world: World
) -> None:
    good = client.post(
        world.url("/validate"),
        json={"definition": fixture("valid/linear.json")},
        headers=world.editor,
    )
    bad = client.post(
        world.url("/validate"),
        json={"definition": fixture("invalid/semantic/cycle.json")},
        headers=world.viewer,
    )

    assert good.status_code == 200
    assert good.json()["valid"] is True
    assert bad.status_code == 200
    report = bad.json()
    assert report["valid"] is False
    assert "UNSUPPORTED_CYCLE" in {issue["code"] for issue in report["issues"]}


def test_validate_diagnoses_structurally_broken_definitions_without_storing_anything(
    client: TestClient, world: World, session: Session
) -> None:
    response = client.post(
        world.url("/validate"),
        json={"definition": {"nodes": [{"id": "a", "type": "nope.nope"}], "edges": []}},
        headers=world.editor,
    )

    assert response.status_code == 200
    codes = {issue["code"] for issue in response.json()["issues"]}
    assert "UNKNOWN_NODE_TYPE" in codes
    assert session.execute(text("select count(*) from workflow_versions")).scalar_one() == 0


def test_validate_is_scoped_to_the_organization(client: TestClient, world: World) -> None:
    cross = world.url("/validate", world.other_workflow)

    response = client.post(cross, json={"definition": {}}, headers=world.editor)

    assert response.status_code == 404


def test_the_version_list_says_when_and_by_whom_each_version_was_saved(
    client: TestClient, world: World
) -> None:
    client.post(
        world.url("/versions"),
        json={"definition": fixture("valid/linear.json")},
        headers=world.editor,
    )

    [summary] = client.get(world.url("/versions"), headers=world.viewer).json()

    editor_id = client.get("/auth/me", headers=world.editor).json()["user_id"]
    assert summary["created_at"]
    assert summary["created_by_id"] == editor_id
    assert summary["created_by_name"]  # the editor's display name, for the history list
