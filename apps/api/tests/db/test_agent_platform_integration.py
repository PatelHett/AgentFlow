"""Wave 1 integration over HTTP (ADR-019 + 020 + 023 + 031): the Agent publish path uses ADR-031's
separation rule and ADR-023's resolver, and the validate endpoint knows the organization's Agent
Versions so ``agent.run`` workflows validate."""

import uuid
from typing import Any

import pytest
from agent_helpers import agent_url as _u
from agent_helpers import create, grant, publish, save
from db_support import Builder
from fastapi import FastAPI
from fastapi.testclient import TestClient
from integration_helpers import Org, make_org

from agentflow_llm import Capability, LLMCapabilityError, LLMConfigurationError
from app.api.agents import get_provider_resolver

pytestmark = pytest.mark.usefixtures("agent_resolver")

PRIVATE, EGRESS = "mailbox.read", "web.search"


def test_publishing_an_agent_with_a_private_data_tool_and_an_egress_tool_is_refused(
    client: TestClient, build_org: Org
) -> None:
    grant(client, build_org, PRIVATE)
    grant(client, build_org, EGRESS)
    agent = create(client, build_org, allowed_tools=[PRIVATE, EGRESS])

    refused = publish(client, build_org, agent["id"])

    assert refused.status_code == 422
    assert refused.json()["code"] == "SEPARATION_CHECK_FAILED"
    assert set(refused.json()["tools"]) == {PRIVATE, EGRESS}


def test_an_agent_with_only_one_kind_of_tool_publishes(client: TestClient, build_org: Org) -> None:
    grant(client, build_org, PRIVATE)
    agent = create(client, build_org, name="reader", allowed_tools=[PRIVATE])

    assert publish(client, build_org, agent["id"]).status_code == 201


def test_only_an_admin_can_set_the_separation_override_and_the_publish_then_succeeds(
    client: TestClient, build_org: Org
) -> None:
    grant(client, build_org, PRIVATE)
    grant(client, build_org, EGRESS)
    tools = [PRIVATE, EGRESS]

    by_editor = client.post(
        _u(build_org),
        headers=build_org.headers["editor"],
        json={**_config(), "allowed_tools": tools, "private_egress_override": True},
    )
    assert by_editor.status_code == 403

    by_admin = client.post(
        _u(build_org),
        headers=build_org.headers["admin"],
        json={**_config(), "allowed_tools": tools, "private_egress_override": True},
    )
    assert by_admin.status_code == 201, by_admin.text
    published = publish(client, build_org, by_admin.json()["id"], role="admin")
    assert published.status_code == 201, published.text
    assert (
        published.json()["config"]["private_egress_override"] is True
    )  # the worker forces approvals


def _config() -> dict[str, Any]:
    from agent_helpers import config

    return config()


class RefusingResolver:
    """ADR-023's resolver interface answering with the typed errors."""

    def __init__(self, error: Exception) -> None:
        self.error = error
        self.needs: list[Capability] = []

    def resolve_llm_provider(self, organization_id: object, requested: object = None, *, needs=()):  # type: ignore[no-untyped-def]  # noqa: ANN001, ANN201
        self.needs = list(needs)
        raise self.error


def test_a_model_without_the_needed_capability_is_refused_at_publish(
    client: TestClient, build_org: Org
) -> None:
    grant(client, build_org, PRIVATE)
    resolver = RefusingResolver(
        LLMCapabilityError("no tools", model="deepseek-r1", missing=("tool_calling",))
    )
    app: FastAPI = client.app  # type: ignore[assignment]
    app.dependency_overrides[get_provider_resolver] = lambda: resolver
    agent = create(client, build_org, allowed_tools=[PRIVATE], model="deepseek-r1")

    refused = publish(client, build_org, agent["id"])

    assert refused.status_code == 422
    assert refused.json()["code"] == "MODEL_MISSING_CAPABILITY"
    assert Capability.TOOL_CALLING in resolver.needs  # tools are held, so tool calling is needed


def test_an_unconfigured_provider_is_refused_at_publish(client: TestClient, build_org: Org) -> None:
    app: FastAPI = client.app  # type: ignore[assignment]
    app.dependency_overrides[get_provider_resolver] = lambda: RefusingResolver(
        LLMConfigurationError("not configured")
    )
    agent = create(client, build_org)

    refused = publish(client, build_org, agent["id"])

    assert refused.json()["code"] == "PROVIDER_NOT_CONFIGURED"


def _definition(version_id: str) -> dict[str, Any]:
    node: dict[str, Any] = {
        "metadata": {"label": "n", "description": None, "position": {"x": 0, "y": 0}},
        "execution": {"timeout_seconds": None, "max_attempts": 1, "retry_backoff_seconds": 0},
        "inputs": [],
        "outputs": [],
    }
    return {
        "schema_version": "1.0",
        "nodes": [
            {**node, "id": "start", "type": "trigger.manual", "category": "trigger", "config": {}},
            {
                **node,
                "id": "agent",
                "type": "agent.run",
                "category": "agent",
                "config": {"agent_version_id": version_id, "inputs": {}},
            },
            {**node, "id": "out", "type": "output", "category": "output", "config": {}},
        ],
        "edges": [
            {"id": "e1", "source": "start", "target": "agent", "source_handle": None},
            {"id": "e2", "source": "agent", "target": "out", "source_handle": None},
        ],
    }


def _validate(client: TestClient, org: Org, workflow: uuid.UUID, version_id: str) -> Any:  # noqa: ANN401
    return client.post(
        f"/organizations/{org.id}/workflows/{workflow}/validate",
        headers=org.headers["viewer"],
        json={"definition": _definition(version_id)},
    ).json()


def test_agent_run_workflows_validate_against_the_organizations_own_agent_versions(
    client: TestClient, build_org: Org, build: Builder
) -> None:
    workflow = build.workflow(build_org.id, build.project(build_org.id))
    agent = create(client, build_org)
    version = publish(client, build_org, agent["id"]).json()["id"]
    other = make_org(client, build, "b")
    foreign_agent = create(client, other, name="theirs")
    foreign = publish(client, other, foreign_agent["id"]).json()["id"]

    known = _validate(client, build_org, workflow, version)
    unknown = _validate(client, build_org, workflow, str(uuid.uuid4()))
    other_org = _validate(client, build_org, workflow, foreign)

    assert known["valid"] is True, known
    assert [i["code"] for i in unknown["issues"]] == ["UNKNOWN_AGENT_VERSION"]
    assert [i["code"] for i in other_org["issues"]] == ["UNKNOWN_AGENT_VERSION"]  # not confirmed


def test_save_keeps_the_override_off_by_default(client: TestClient, build_org: Org) -> None:
    agent = create(client, build_org)

    saved = save(client, build_org, agent, system_prompt="changed")

    assert saved.json()["draft"]["private_egress_override"] is False
