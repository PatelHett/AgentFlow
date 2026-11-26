"""ADR-026 x ADR-029/030: memory never travels. A Bundle export holds no memory entry or memory
setting, a Template made from a Workflow holds none, and cloning (built-in or organization
Template) and importing neither read nor create memory in either organization."""

import json
import uuid
from typing import Any

import pytest
from bundle_helpers import Fixture, make_project, post_bundle
from fastapi.testclient import TestClient
from integration_helpers import Org
from sqlalchemy import text
from sqlalchemy.orm import Session

pytestmark = pytest.mark.usefixtures("agent_resolver")

SECRET_VALUE = "memory-value-that-must-never-travel"
NAMESPACE = "memns-private"
KEY = "memkey-private"


def _seed(session: Session, org: uuid.UUID) -> None:
    session.execute(
        text(
            "insert into organization_memory_settings (organization_id, memory_enabled, "
            "retention_days) values (:o, true, 45)"
        ),
        {"o": org},
    )
    session.execute(
        text(
            "insert into memory_entries (organization_id, scope, namespace, key, value, "
            "provenance, expires_at) values (:o, 'persistent', :n, :k, :v, cast(:p as jsonb), "
            "clock_timestamp() + interval '30 days')"
        ),
        {
            "o": org,
            "n": NAMESPACE,
            "k": KEY,
            "v": SECRET_VALUE,
            "p": json.dumps({"step_id": "n1", "source_labels": [], "written_by": "agent"}),
        },
    )
    session.commit()


def _memory_state(session: Session) -> list[tuple[Any, ...]]:
    session.expire_all()
    entries = session.execute(
        text("select organization_id, namespace, key, value from memory_entries order by 1, 2, 3")
    ).all()
    settings = session.execute(
        text(
            "select organization_id, memory_enabled, retention_days "
            "from organization_memory_settings order by 1"
        )
    ).all()
    return [tuple(r) for r in entries] + [tuple(r) for r in settings]


def _assert_clean(payload: Any) -> None:  # noqa: ANN401
    text_ = json.dumps(payload)
    for forbidden in (SECRET_VALUE, NAMESPACE, KEY, "retention_days", "memory_enabled"):
        assert forbidden not in text_


def test_export_and_template_and_clone_carry_no_memory_and_create_none(
    client: TestClient, build_org: Org, session: Session
) -> None:
    fx = Fixture(client, build_org)
    _seed(session, build_org.id)
    before = _memory_state(session)

    exported = fx.export()
    assert exported.status_code == 200, exported.text
    bundle = exported.json()
    _assert_clean(bundle)

    base = f"/organizations/{build_org.id}/templates"
    made = client.post(
        base,
        headers=build_org.headers["admin"],
        json={"workflow_id": fx.workflow_id, "name": "no memory", "description": "d"},
    )
    assert made.status_code in (200, 201), made.text
    _assert_clean(made.json())
    template_id = made.json()["id"]
    detail = client.get(base, headers=build_org.headers["viewer"])
    assert detail.status_code == 200, detail.text
    _assert_clean(detail.json())

    published = client.post(f"{base}/{template_id}/publish", headers=build_org.headers["admin"])
    assert published.status_code == 200, published.text
    project = make_project(client, build_org, "Clones")
    cloned = client.post(
        f"{base}/{template_id}/clone",
        headers=build_org.headers["editor"],
        json={"project_id": project},
    )
    assert cloned.status_code == 201, cloned.text
    _assert_clean(cloned.json())
    builtin = client.post(
        f"{base}/builtin/unread-message-summary/clone",
        headers=build_org.headers["editor"],
        json={"project_id": project},
    )
    assert builtin.status_code == 201, builtin.text
    _assert_clean(builtin.json())
    imported = post_bundle(client, build_org, project, bundle)
    assert imported.status_code in (200, 201), imported.text
    _assert_clean(imported.json())

    assert _memory_state(session) == before  # nothing read into, written to or created by any path
