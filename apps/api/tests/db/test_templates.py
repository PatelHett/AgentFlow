"""ADR-029 acceptance: built-in and organization Templates, cloning."""

import json
from pathlib import Path
from typing import Any

import pytest
from agent_helpers import agent_url, grant
from bundle_helpers import Fixture, make_project, post_bundle, resealed
from db_support import Builder
from fastapi.testclient import TestClient
from integration_helpers import Org, make_org
from sqlalchemy import select
from sqlalchemy.orm import Session

from agentflow_llm import FactoryProviderResolver, MockProvider
from app.api.agents import get_provider_resolver
from app.api.dependencies import get_execution_dispatcher, get_schedule_backend
from app.api.templates import get_builtin_catalog
from app.models import AuditLog, WorkflowTemplate
from app.services.bundle_format import find_secret
from app.services.template_catalog import DEFAULT_ROOT, BuiltinCatalog

pytestmark = pytest.mark.usefixtures("agent_resolver")

SHIPPED = sorted(p for p in DEFAULT_ROOT.glob("*/*.json"))
FIRST_SET = {
    "unread-message-summary",
    "daily-tech-news",
    "daily-mailbox-digest",
    "web-page-summary",
    "approved-http-request",
}


@pytest.fixture
def other(client: TestClient, build: Builder) -> Org:
    return make_org(client, build, "b")


def _base(org: Org) -> str:
    return f"/organizations/{org.id}/templates"


def _clone_builtin(
    client: TestClient, org: Org, slug: str, project: str, role: str = "editor", **extra: Any
) -> Any:  # noqa: ANN401
    return client.post(
        f"{_base(org)}/builtin/{slug}/clone",
        headers=org.headers[role],
        json={"project_id": project, **extra},
    )


def _agents(client: TestClient, org: Org) -> list[dict[str, Any]]:
    response = client.get(agent_url(org) + "?include_archived=true", headers=org.headers["viewer"])
    body: list[dict[str, Any]] = response.json()
    return body


def _counts(client: TestClient, org: Org) -> tuple[int, int]:
    workflows = client.get(f"/organizations/{org.id}/workflows", headers=org.headers["viewer"])
    return len(workflows.json()), len(_agents(client, org))


def _latest(client: TestClient, org: Org, workflow_id: str) -> dict[str, Any]:
    response = client.get(
        f"/organizations/{org.id}/workflows/{workflow_id}/versions/latest",
        headers=org.headers["viewer"],
    )
    definition: dict[str, Any] = response.json()["definition"]
    return definition


def _write_template(
    root: Path, slug: str, version: int, bundle: dict[str, Any], **meta: Any
) -> None:
    folder = root / slug
    folder.mkdir(parents=True, exist_ok=True)
    envelope = {
        "template": {
            "slug": slug,
            "template_version": version,
            "title": slug,
            "description": "",
            "requires": {"tools": [], "connections": []},
            "needs_adrs": [],
            **meta,
        },
        "bundle": resealed(bundle),
    }
    (folder / f"{version}.json").write_text(json.dumps(envelope))


def _override_catalog(client: TestClient, root: Path) -> None:
    app: Any = client.app
    app.dependency_overrides[get_builtin_catalog] = lambda: BuiltinCatalog(root)


def _org_template(client: TestClient, org: Org, fx: Fixture, name: str = "My template") -> Any:  # noqa: ANN401
    return client.post(
        _base(org),
        headers=org.headers["admin"],
        json={"workflow_id": fx.workflow_id, "name": name, "description": "d"},
    )


# -- built-in files -------------------------------------------------------------------------


def test_the_first_set_of_built_in_templates_ships() -> None:
    assert {p.parent.name for p in SHIPPED} >= FIRST_SET


@pytest.mark.parametrize("path", SHIPPED, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_every_built_in_template_file_passes_the_import_validation(
    client: TestClient, build_org: Org, path: Path
) -> None:
    envelope = json.loads(path.read_text())
    bundle = envelope["bundle"]
    project = make_project(client, build_org)

    imported = post_bundle(client, build_org, project, bundle)  # schema, hash, limits, validator

    assert imported.status_code == 201, imported.text
    assert find_secret(bundle) is None
    assert all(
        n["config"].get("connection_id") is None for n in bundle["workflow"]["definition"]["nodes"]
    )
    assert path.stat().st_size <= 256 * 1024
    assert envelope["template"]["slug"] == path.parent.name
    assert envelope["template"]["template_version"] == int(path.stem)


# -- cloning --------------------------------------------------------------------------------


def test_cloning_creates_new_objects_in_the_cloners_organization_only(
    client: TestClient, build_org: Org, other: Org
) -> None:
    theirs = Fixture(client, other, tag="b")  # the other organization has its own objects
    their_agent_ids = {a["id"] for a in _agents(client, other)}
    project = make_project(client, build_org)
    before = _counts(client, build_org)

    response = _clone_builtin(client, build_org, "unread-message-summary", project)

    assert response.status_code == 201, response.text
    report = response.json()
    assert report["workflow_id"] != theirs.workflow_id
    assert _counts(client, build_org) == (before[0] + 1, before[1] + 1)
    new_agents = _agents(client, build_org)
    assert {a["id"] for a in new_agents}.isdisjoint(their_agent_ids)
    assert {a["source"] for a in new_agents} == {"built-in"}
    assert all(a["latest_version"] == 1 and not a["imported_unreviewed"] for a in new_agents)
    definition = _latest(client, build_org, report["workflow_id"])
    run = next(n for n in definition["nodes"] if n["type"] == "agent.run")
    versions = client.get(
        agent_url(build_org, f"/{new_agents[0]['id']}/versions"),
        headers=build_org.headers["viewer"],
    ).json()
    assert run["config"]["agent_version_id"] in {v["id"] for v in versions}
    assert theirs.agent_version_id != run["config"]["agent_version_id"]
    assert _counts(client, other)[1] == len(their_agent_ids)  # nothing was created over there
    assert report["origin"] == {
        "kind": "template",
        "source": "built-in",
        "slug": "unread-message-summary",
        "template_version": 1,
    }


def test_an_organization_template_clone_never_reuses_the_source_agents(
    client: TestClient, build_org: Org
) -> None:
    fx = Fixture(client, build_org)
    template = _org_template(client, build_org, fx)
    assert template.status_code == 201, template.text
    client.post(
        f"{_base(build_org)}/{template.json()['id']}/publish", headers=build_org.headers["admin"]
    )
    project = make_project(client, build_org, "Target")

    cloned = client.post(
        f"{_base(build_org)}/{template.json()['id']}/clone",
        headers=build_org.headers["editor"],
        json={"project_id": project},
    )

    assert cloned.status_code == 201, cloned.text
    run = next(
        n
        for n in _latest(client, build_org, cloned.json()["workflow_id"])["nodes"]
        if n["type"] == "agent.run"
    )
    assert run["config"]["agent_version_id"] != fx.agent_version_id
    assert len(_agents(client, build_org)) == 2
    sources = {a["source"] for a in _agents(client, build_org)}
    assert f"template:{template.json()['id']}" in sources


def test_after_cloning_every_connection_is_unbound(client: TestClient, build_org: Org) -> None:
    project = make_project(client, build_org)

    report = _clone_builtin(client, build_org, "unread-message-summary", project).json()

    tool_nodes = [
        n
        for n in _latest(client, build_org, report["workflow_id"])["nodes"]
        if n["type"] == "action.tool"
    ]
    assert tool_nodes and all(n["config"]["connection_id"] is None for n in tool_nodes)
    assert [i["name"] for i in report["items"] if i["kind"] == "connection_unbound"]


def test_the_clone_report_lists_tools_and_missing_grants_and_an_unknown_tool_blocks(
    client: TestClient, build_org: Org, tmp_path: Path
) -> None:
    project = make_project(client, build_org)
    not_granted = _clone_builtin(client, build_org, "unread-message-summary", project).json()
    tools = {t["name"]: t for t in not_granted["required_tools"]}
    assert tools["mailbox.read"] == {"name": "mailbox.read", "registered": True, "granted": False}
    assert ("tool_not_granted", "mailbox.read") in {
        (i["kind"], i["name"]) for i in not_granted["items"]
    }

    grant(client, build_org, "mailbox.read")
    project2 = make_project(client, build_org, "Second")
    granted = _clone_builtin(client, build_org, "unread-message-summary", project2).json()
    assert {t["name"]: t["granted"] for t in granted["required_tools"]}["mailbox.read"] is True
    assert "tool_not_granted" not in {i["kind"] for i in granted["items"]}

    fx = Fixture(client, build_org, tag="u")
    bundle = fx.export().json()
    read = next(n for n in bundle["workflow"]["definition"]["nodes"] if n["id"] == "read")
    read["config"]["tool"] = "nope.tool"
    bundle["tools"] = ["nope.tool"]
    _write_template(tmp_path, "broken", 1, bundle)
    _override_catalog(client, tmp_path)
    before = _counts(client, build_org)

    refused = _clone_builtin(client, build_org, "broken", project)

    assert refused.status_code == 422
    assert refused.json()["code"] == "clone_validation_failed"
    assert "UNKNOWN_TOOL" in {i["code"] for i in refused.json()["issues"]}
    assert _counts(client, build_org) == before


def test_a_new_built_in_version_does_not_change_an_existing_clone(
    client: TestClient, build_org: Org, tmp_path: Path
) -> None:
    fx = Fixture(client, build_org)
    bundle = fx.export().json()
    _write_template(tmp_path, "mine", 1, bundle)
    _override_catalog(client, tmp_path)
    project = make_project(client, build_org, "Target")
    report = _clone_builtin(client, build_org, "mine", project).json()
    before = _latest(client, build_org, report["workflow_id"])
    versions_before = client.get(
        f"/organizations/{build_org.id}/workflows/{report['workflow_id']}/versions",
        headers=build_org.headers["viewer"],
    ).json()

    changed = json.loads(json.dumps(bundle))
    changed["workflow"]["name"] = "Renamed in version 2"
    changed["agents"][0]["config"]["system_prompt"] = "A different prompt."
    _write_template(tmp_path, "mine", 2, changed)

    assert _latest(client, build_org, report["workflow_id"]) == before
    assert (
        client.get(
            f"/organizations/{build_org.id}/workflows/{report['workflow_id']}/versions",
            headers=build_org.headers["viewer"],
        ).json()
        == versions_before
    )
    origin = client.get(
        f"/organizations/{build_org.id}/workflows/{report['workflow_id']}/template-origin",
        headers=build_org.headers["viewer"],
    ).json()
    assert origin["template_version"] == 1
    assert origin["newer_version_exists"] is True
    assert origin["latest_version"] == 2


def test_clone_and_template_roles(client: TestClient, build_org: Org) -> None:
    fx = Fixture(client, build_org)
    project = make_project(client, build_org, "Target")

    assert (
        _clone_builtin(client, build_org, "unread-message-summary", project, "viewer").status_code
        == 403
    )
    assert (
        _clone_builtin(client, build_org, "unread-message-summary", project, "editor").status_code
        == 201
    )

    forbidden = client.post(
        _base(build_org),
        headers=build_org.headers["editor"],
        json={"workflow_id": fx.workflow_id, "name": "no"},
    )
    assert forbidden.status_code == 403
    created = _org_template(client, build_org, fx)
    assert created.status_code == 201
    template_id = created.json()["id"]
    for role in ("viewer", "editor"):
        for action in ("publish", "unpublish"):
            denied = client.post(
                f"{_base(build_org)}/{template_id}/{action}", headers=build_org.headers[role]
            )
            assert denied.status_code == 403
    for role in ("owner", "admin"):
        assert (
            client.post(
                f"{_base(build_org)}/{template_id}/publish", headers=build_org.headers[role]
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"{_base(build_org)}/{template_id}/unpublish", headers=build_org.headers[role]
            ).status_code
            == 200
        )
    # a Viewer browses what is published, an Editor cannot see drafts
    client.post(f"{_base(build_org)}/{template_id}/publish", headers=build_org.headers["admin"])
    listed = client.get(_base(build_org), headers=build_org.headers["viewer"]).json()
    assert [t["id"] for t in listed["organization"]] == [template_id]


def test_another_organizations_template_is_a_404(
    client: TestClient, build_org: Org, other: Org
) -> None:
    fx = Fixture(client, build_org)
    template_id = _org_template(client, build_org, fx).json()["id"]
    client.post(f"{_base(build_org)}/{template_id}/publish", headers=build_org.headers["admin"])
    project = make_project(client, other)

    cloned = client.post(
        f"{_base(other)}/{template_id}/clone",
        headers=other.headers["editor"],
        json={"project_id": project},
    )
    published = client.post(f"{_base(other)}/{template_id}/publish", headers=other.headers["admin"])

    assert cloned.status_code == 404
    assert published.status_code == 404
    assert client.get(_base(other), headers=other.headers["admin"]).json()["organization"] == []


def test_saving_a_template_strips_connection_ids_and_fails_on_a_detectable_secret(
    client: TestClient, build_org: Org, session: Session
) -> None:
    fx = Fixture(client, build_org)
    created = _org_template(client, build_org, fx)

    stored = session.execute(select(WorkflowTemplate.bundle)).scalar_one()
    assert created.status_code == 201
    assert fx.connection_id not in json.dumps(stored)

    leaked = client.patch(
        f"/organizations/{build_org.id}/workflows/{fx.workflow_id}",
        headers=build_org.headers["editor"],
        json={"description": "key sk-abcdefghijklmnopqrstuvwxyz0123456789"},
    )
    assert leaked.status_code == 200
    refused = _org_template(client, build_org, fx, name="Second")

    assert refused.status_code == 422
    assert refused.json()["code"] == "template_contains_secret"
    assert refused.json()["path"] == "workflow.description"
    assert "sk-abcdef" not in refused.text


def test_unpublishing_or_deleting_a_template_leaves_clones_intact(
    client: TestClient, build_org: Org
) -> None:
    fx = Fixture(client, build_org)
    template_id = _org_template(client, build_org, fx).json()["id"]
    admin = build_org.headers["admin"]
    client.post(f"{_base(build_org)}/{template_id}/publish", headers=admin)
    project = make_project(client, build_org, "Target")
    clone = client.post(
        f"{_base(build_org)}/{template_id}/clone",
        headers=build_org.headers["editor"],
        json={"project_id": project},
    ).json()
    before = _counts(client, build_org)
    definition = _latest(client, build_org, clone["workflow_id"])

    assert (
        client.post(f"{_base(build_org)}/{template_id}/unpublish", headers=admin).status_code == 200
    )
    assert client.delete(f"{_base(build_org)}/{template_id}", headers=admin).status_code == 204

    assert _counts(client, build_org) == before
    assert _latest(client, build_org, clone["workflow_id"]) == definition
    assert client.get(_base(build_org), headers=admin).json()["organization"] == []


def test_a_failing_clone_leaves_no_partial_objects(
    client: TestClient, build_org: Org, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = make_project(client, build_org)
    before = _counts(client, build_org)

    def boom(*args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
        raise RuntimeError("database failure")

    monkeypatch.setattr("app.services.templates.WorkflowVersionRepository.create_next", boom)

    response = _clone_builtin(client, build_org, "unread-message-summary", project)

    assert response.status_code == 500
    assert _counts(client, build_org) == before


def test_cloning_creates_no_schedule_and_runs_nothing(client: TestClient, build_org: Org) -> None:
    project = make_project(client, build_org)
    app: Any = client.app
    calls: list[str] = []

    class Spy:
        def __getattr__(self, name: str) -> Any:  # noqa: ANN401
            calls.append(name)
            raise AssertionError(f"clone touched {name}")

    class CountingResolver(FactoryProviderResolver):
        def resolve_llm_provider(self, *args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
            calls.append("resolve_llm_provider")
            return super().resolve_llm_provider(*args, **kwargs)

    app.dependency_overrides[get_execution_dispatcher] = lambda: Spy()
    app.dependency_overrides[get_schedule_backend] = lambda: Spy()
    app.dependency_overrides[get_provider_resolver] = lambda: CountingResolver(
        lambda: MockProvider()
    )
    try:
        response = _clone_builtin(client, build_org, "daily-tech-news", project)
    finally:
        del app.dependency_overrides[get_execution_dispatcher]
        del app.dependency_overrides[get_schedule_backend]

    assert response.status_code == 201, response.text
    assert calls == []
    workflow = response.json()["workflow_id"]
    schedules = client.get(
        f"/organizations/{build_org.id}/schedules?workflow_id={workflow}",
        headers=build_org.headers["viewer"],
    )
    assert schedules.json() == []
    runs = client.get(
        f"/organizations/{build_org.id}/executions", headers=build_org.headers["viewer"]
    )
    assert runs.status_code == 200
    assert workflow not in json.dumps(runs.json())


def test_templates_whose_dependencies_are_not_built_are_not_listed(
    client: TestClient, build_org: Org, tmp_path: Path
) -> None:
    fx = Fixture(client, build_org)
    bundle = fx.export().json()
    _write_template(
        tmp_path, "ready", 1, bundle, requires={"tools": ["mailbox.read"], "connections": []}
    )
    _write_template(
        tmp_path, "later", 1, bundle, requires={"tools": ["future.tool"], "connections": []}
    )
    _override_catalog(client, tmp_path)

    listed = client.get(_base(build_org), headers=build_org.headers["viewer"]).json()

    assert [t["id"] for t in listed["builtin"]] == ["ready"]
    assert listed["builtin"][0]["kind"] == "built-in"


def test_clone_and_template_actions_appear_in_the_audit_log(
    client: TestClient, build_org: Org, session: Session
) -> None:
    fx = Fixture(client, build_org)
    template_id = _org_template(client, build_org, fx).json()["id"]
    admin = build_org.headers["admin"]
    client.post(f"{_base(build_org)}/{template_id}/publish", headers=admin)
    project = make_project(client, build_org, "Target")
    _clone_builtin(client, build_org, "unread-message-summary", project)
    client.post(f"{_base(build_org)}/{template_id}/unpublish", headers=admin)
    client.delete(f"{_base(build_org)}/{template_id}", headers=admin)

    actions = set(session.scalars(select(AuditLog.action)))

    assert {
        "template.created",
        "template.published",
        "template.unpublished",
        "template.deleted",
        "template.cloned",
    } <= actions
