"""Deleting a Workflow: a soft delete (archive), so its Executions, approvals and audit stay."""

from typing import Any

import pytest
from bundle_helpers import make_project
from db_support import Builder
from fastapi.testclient import TestClient
from integration_helpers import Org, make_org
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog
from app.seed import DEMO_WORKFLOW


@pytest.fixture
def org(client: TestClient, build: Builder) -> Org:
    return make_org(client, build, "wd")


def _workflows(org: Org) -> str:
    return f"/organizations/{org.id}/workflows"


def _create(client: TestClient, org: Org, project: str, name: str) -> Any:  # noqa: ANN401
    return client.post(
        _workflows(org), headers=org.headers["editor"], json={"project_id": project, "name": name}
    )


def _names(client: TestClient, org: Org, query: str = "") -> list[str]:
    response = client.get(_workflows(org) + query, headers=org.headers["viewer"])
    assert response.status_code == 200, response.text
    return [w["name"] for w in response.json()]


def test_delete_hides_the_workflow_and_keeps_it_readable(
    client: TestClient, org: Org, session: Session
) -> None:
    project = make_project(client, org)
    workflow = _create(client, org, project, "Old flow").json()["id"]

    response = client.delete(f"{_workflows(org)}/{workflow}", headers=org.headers["editor"])

    assert response.status_code == 204, response.text
    assert "Old flow" not in _names(client, org)
    assert "Old flow" in _names(client, org, "?include_archived=true")
    # Past Executions still name their workflow: reading it by id keeps working.
    detail = client.get(f"{_workflows(org)}/{workflow}", headers=org.headers["viewer"])
    assert detail.status_code == 200
    assert detail.json()["archived_at"] is not None
    actions = session.scalars(select(AuditLog.action).where(AuditLog.organization_id == org.id))
    assert "workflow.deleted" in list(actions)


def test_a_deleted_workflow_cannot_be_run(client: TestClient, org: Org) -> None:
    project = make_project(client, org)
    workflow = _create(client, org, project, "Gone").json()["id"]
    saved = client.post(
        f"{_workflows(org)}/{workflow}/versions",
        headers=org.headers["editor"],
        json={"definition": DEMO_WORKFLOW},
    )
    assert saved.status_code == 201, saved.text  # runnable: only the delete can refuse the run
    client.delete(f"{_workflows(org)}/{workflow}", headers=org.headers["editor"])

    run = client.post(
        f"/organizations/{org.id}/executions",
        headers=org.headers["editor"],
        json={"workflow_id": workflow},
    )
    assert run.status_code == 409


def test_viewers_cannot_delete_and_unknown_ids_are_404(client: TestClient, org: Org) -> None:
    project = make_project(client, org)
    workflow = _create(client, org, project, "Kept").json()["id"]

    viewer = client.delete(f"{_workflows(org)}/{workflow}", headers=org.headers["viewer"])
    assert viewer.status_code == 403
    missing = client.delete(
        f"{_workflows(org)}/00000000-0000-4000-8000-000000000000", headers=org.headers["editor"]
    )
    assert missing.status_code == 404
    assert "Kept" in _names(client, org)


def test_another_organization_cannot_delete_it(
    client: TestClient, org: Org, build: Builder
) -> None:
    project = make_project(client, org)
    workflow = _create(client, org, project, "Mine").json()["id"]
    other = make_org(client, build, "wd-other")

    response = client.delete(
        f"/organizations/{other.id}/workflows/{workflow}", headers=other.headers["owner"]
    )
    assert response.status_code == 404
    assert "Mine" in _names(client, org)


def test_a_deleted_workflows_name_can_be_used_again(client: TestClient, org: Org) -> None:
    project = make_project(client, org)
    first = _create(client, org, project, "Daily digest").json()["id"]
    client.delete(f"{_workflows(org)}/{first}", headers=org.headers["editor"])

    again = _create(client, org, project, "Daily digest")

    assert again.status_code == 201, again.text
    # Restoring the old one now would clash with the live name.
    restore = client.patch(
        f"{_workflows(org)}/{first}", headers=org.headers["editor"], json={"archived": False}
    )
    assert restore.status_code == 409


def test_a_duplicate_live_name_is_a_conflict_not_a_server_error(
    client: TestClient, org: Org
) -> None:
    project = make_project(client, org)
    assert _create(client, org, project, "Same").status_code == 201

    duplicate = _create(client, org, project, "Same")

    assert duplicate.status_code == 409
    assert duplicate.json() == {"detail": "conflict"}  # fixed body; the web app words it
