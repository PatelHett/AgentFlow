"""The Approvals inbox: listing decided requests, the workflow each request belongs to, and the
organization setting ``owners_may_self_approve`` (Owners and Admins may approve runs they started).
"""

import datetime as dt
import json
from typing import cast

import pytest
from db_support import Builder
from fastapi import FastAPI
from fastapi.testclient import TestClient
from integration_helpers import Org
from sqlalchemy import text
from sqlalchemy.orm import Session
from test_approval_api import FakeSignaler, ask, url

from app.api.dependencies import get_approval_signaler, get_execution_dispatcher


@pytest.fixture
def signaler(client: TestClient) -> FakeSignaler:
    fake = FakeSignaler()
    app = cast(FastAPI, client.app)
    app.dependency_overrides[get_approval_signaler] = lambda: fake
    app.dependency_overrides[get_execution_dispatcher] = lambda: None
    return fake


def settings_url(org: Org) -> str:
    return url(org, "/settings")


def turn_on(client: TestClient, org: Org) -> None:
    response = client.put(
        settings_url(org), headers=org.headers["owner"], json={"owners_may_self_approve": True}
    )
    assert response.status_code == 200, response.text


# --- the setting ----------------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["owner", "admin", "editor", "viewer"])
def test_everyone_reads_the_setting_and_it_defaults_to_off(
    client: TestClient, build_org: Org, role: str
) -> None:
    response = client.get(settings_url(build_org), headers=build_org.headers[role])

    assert response.status_code == 200
    assert response.json() == {"owners_may_self_approve": False}


@pytest.mark.parametrize("role", ["owner", "admin"])
def test_owners_and_admins_change_the_setting_and_it_is_audited(
    client: TestClient, session: Session, build_org: Org, role: str
) -> None:
    response = client.put(
        settings_url(build_org),
        headers=build_org.headers[role],
        json={"owners_may_self_approve": True},
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"owners_may_self_approve": True}
    shown = client.get(settings_url(build_org), headers=build_org.headers["viewer"])
    assert shown.json() == {"owners_may_self_approve": True}
    audit = session.execute(
        text(
            "select details from audit_logs where organization_id = :o "
            "and action = 'approval.settings_updated'"
        ),
        {"o": build_org.id},
    ).all()
    assert [a.details for a in audit] == [{"owners_may_self_approve": True}]


@pytest.mark.parametrize("role", ["editor", "viewer"])
def test_editors_and_viewers_cannot_change_the_setting(
    client: TestClient, build_org: Org, role: str
) -> None:
    response = client.put(
        settings_url(build_org),
        headers=build_org.headers[role],
        json={"owners_may_self_approve": True},
    )

    assert response.status_code == 403
    shown = client.get(settings_url(build_org), headers=build_org.headers["owner"])
    assert shown.json() == {"owners_may_self_approve": False}


def test_the_setting_belongs_to_one_organization(
    client: TestClient, build: Builder, build_org: Org
) -> None:
    from integration_helpers import make_org

    other = make_org(client, build, "b")
    turn_on(client, build_org)

    shown = client.get(settings_url(other), headers=other.headers["owner"])
    assert shown.json() == {"owners_may_self_approve": False}


# --- separation of duties with the setting --------------------------------------------------------


def test_off_the_requester_is_refused_when_another_approver_exists(
    client: TestClient, build: Builder, session: Session, build_org: Org, signaler: FakeSignaler
) -> None:
    mine = ask(session, build, build_org, requested_by="owner")

    refused = client.post(
        url(build_org, f"/{mine.id}/approve"), headers=build_org.headers["owner"], json={}
    )

    assert refused.status_code == 403
    assert refused.json() == {"detail": "forbidden", "code": "separation_of_duties"}
    assert signaler.signals == []


@pytest.mark.parametrize("role", ["owner", "admin"])
def test_on_an_owner_or_admin_approves_their_own_run_and_the_audit_says_so(
    client: TestClient,
    build: Builder,
    session: Session,
    build_org: Org,
    signaler: FakeSignaler,
    role: str,
) -> None:
    turn_on(client, build_org)
    mine = ask(session, build, build_org, requested_by=role)

    approved = client.post(
        url(build_org, f"/{mine.id}/approve"), headers=build_org.headers[role], json={}
    )

    assert approved.status_code == 200, approved.text
    assert approved.json()["decided_by_id"] == str(build_org.user_ids[role])
    [details] = session.execute(
        text("select details from audit_logs where resource_id = :i"), {"i": mine.id}
    ).scalars()
    assert details["self_approved"] is True
    assert len(signaler.signals) == 1


def test_a_decision_by_someone_else_is_not_marked_self_approved(
    client: TestClient, build: Builder, session: Session, build_org: Org, signaler: FakeSignaler
) -> None:
    turn_on(client, build_org)
    theirs = ask(session, build, build_org, requested_by="editor")

    client.post(url(build_org, f"/{theirs.id}/approve"), headers=build_org.headers["admin"])

    [details] = session.execute(
        text("select details from audit_logs where resource_id = :i"), {"i": theirs.id}
    ).scalars()
    assert details["self_approved"] is False


def test_on_editors_still_cannot_decide(
    client: TestClient, build: Builder, session: Session, build_org: Org, signaler: FakeSignaler
) -> None:
    turn_on(client, build_org)
    mine = ask(session, build, build_org, requested_by="editor")

    response = client.post(
        url(build_org, f"/{mine.id}/approve"), headers=build_org.headers["editor"], json={}
    )

    assert response.status_code == 403


# --- the inbox list -------------------------------------------------------------------------------


def _decide(client: TestClient, org: Org, request_id: object, verb: str) -> None:
    response = client.post(url(org, f"/{request_id}/{verb}"), headers=org.headers["owner"])
    assert response.status_code == 200, response.text


def test_decided_lists_approved_rejected_and_expired_but_not_pending(
    client: TestClient, build: Builder, session: Session, build_org: Org, signaler: FakeSignaler
) -> None:
    approved = ask(session, build, build_org)
    rejected = ask(session, build, build_org)
    lapsed = ask(session, build, build_org, expires_at="2000-01-01T00:00:00+00:00")
    pending = ask(session, build, build_org)
    _decide(client, build_org, approved.id, "approve")
    _decide(client, build_org, rejected.id, "reject")

    def listed(status: str) -> dict[str, str]:
        response = client.get(
            url(build_org), params={"status": status}, headers=build_org.headers["admin"]
        )
        assert response.status_code == 200, response.text
        return {i["id"]: i["status"] for i in response.json()["items"]}

    assert listed("decided") == {
        str(approved.id): "approved",
        str(rejected.id): "rejected",
        str(lapsed.id): "expired",
    }
    assert listed("pending") == {str(pending.id): "pending"}
    # a pending request past its expiry is expired, even before the worker settles it
    assert listed("expired") == {str(lapsed.id): "expired"}
    assert listed("approved") == {str(approved.id): "approved"}


def test_each_request_names_its_workflow_and_node_label(
    client: TestClient, build: Builder, session: Session, build_org: Org, signaler: FakeSignaler
) -> None:
    unlabeled = ask(session, build, build_org)
    workflow = build.workflow(build_org.id, build.project(build_org.id), name="Refund desk")
    version = session.execute(
        text(
            "insert into workflow_versions (organization_id, workflow_id, version_number, "
            "definition) values (:o, :w, 1, cast(:d as jsonb)) returning id"
        ),
        {
            "o": build_org.id,
            "w": workflow,
            "d": json.dumps(
                {
                    "nodes": [{"id": "ask", "metadata": {"label": "Check the refund"}}],
                    "edges": [],
                }
            ),
        },
    ).scalar_one()
    execution = build.execution(build_org.id, workflow, version, status="WAITING_APPROVAL")
    labeled = session.execute(
        text(
            "insert into approval_requests (organization_id, execution_id, node_id, "
            "requested_action, expires_at) values (:o, :e, 'ask', cast(:a as jsonb), "
            "'2030-01-01T12:10:00+00:00') returning id"
        ),
        {"o": build_org.id, "e": execution, "a": json.dumps({"kind": "gate"})},
    ).scalar_one()

    items = {
        i["id"]: i
        for i in client.get(url(build_org), headers=build_org.headers["admin"]).json()["items"]
    }

    assert items[str(labeled)]["workflow_id"] == str(workflow)
    assert items[str(labeled)]["workflow_name"] == "Refund desk"
    assert items[str(labeled)]["node_label"] == "Check the refund"
    assert items[str(unlabeled.id)]["workflow_name"].startswith("workflow-")
    assert items[str(unlabeled.id)]["node_label"] is None
    shown = client.get(url(build_org, f"/{labeled}"), headers=build_org.headers["admin"])
    assert shown.json()["workflow_name"] == "Refund desk"


def test_the_decided_list_pages_newest_first(
    client: TestClient, build: Builder, session: Session, build_org: Org, signaler: FakeSignaler
) -> None:
    rows = [ask(session, build, build_org) for _ in range(3)]
    for row in rows:
        _decide(client, build_org, row.id, "reject")

    first = client.get(
        url(build_org), params={"status": "decided", "limit": 2}, headers=build_org.headers["admin"]
    ).json()
    second = client.get(
        url(build_org),
        params={"status": "decided", "limit": 2, "cursor": first["next_cursor"]},
        headers=build_org.headers["admin"],
    ).json()

    assert len(first["items"]) == 2 and first["next_cursor"] is not None
    assert len(second["items"]) == 1 and second["next_cursor"] is None
    seen = {i["id"] for i in first["items"] + second["items"]}
    assert seen == {str(r.id) for r in rows}
    assert dt.datetime.fromisoformat(first["items"][0]["created_at"]) >= dt.datetime.fromisoformat(
        second["items"][0]["created_at"]
    )
