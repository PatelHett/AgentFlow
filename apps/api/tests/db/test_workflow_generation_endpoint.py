"""Seam 4: POST /organizations/{org}/workflows/generate (ADR-009). Mocked LLM, real auth + DB."""

import json
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from auth_helpers import bearer, login, login_headers
from db_support import Builder
from fastapi.testclient import TestClient

from agentflow_llm import MockProvider, OpenAISettings
from app.api.dependencies import get_llm_provider, get_llm_settings

PROPOSAL = json.dumps(
    {
        "nodes": [
            {
                "id": "start",
                "type": "trigger.manual",
                "label": "Start",
                "explanation": "Starts the workflow.",
                "config": {},
            },
            {
                "id": "ask",
                "type": "agent.llm",
                "label": "Summarize",
                "explanation": "Summarizes the input.",
                "config": {"prompt": "Summarize"},
            },
        ],
        "edges": [{"source": "start", "target": "ask"}],
        "warnings": [],
        "clarification_questions": [],
    }
)


@dataclass
class Setup:
    org: uuid.UUID
    other_org: uuid.UUID
    headers: dict[str, dict[str, str]]
    provider: MockProvider

    def url(self, org: uuid.UUID | None = None) -> str:
        return f"/organizations/{org or self.org}/workflows/generate"


def enroll(client: TestClient, build: Builder, org: uuid.UUID, email: str, role: str) -> None:
    user_id = client.get("/auth/me", headers=bearer(login(client, email))).json()["user_id"]
    build.member(org, uuid.UUID(user_id), role)


@pytest.fixture
def setup(client: TestClient, build: Builder) -> Iterator[Setup]:
    org, other = build.org(), build.org()
    for role in ("owner", "admin", "editor", "viewer"):
        enroll(client, build, org, f"{role}@example.com", role)
    enroll(client, build, other, "outsider@example.com", "owner")
    provider = MockProvider()
    app = client.app
    app.dependency_overrides[get_llm_provider] = lambda: provider  # type: ignore[attr-defined]
    headers = {
        r: login_headers(client, f"{r}@example.com")
        for r in ("owner", "admin", "editor", "viewer", "outsider")
    }
    yield Setup(org, other, headers, provider)


def generate(client: TestClient, s: Setup, role: str, text: str = "Summarize my input") -> Any:
    return client.post(s.url(), headers=s.headers[role], json={"description": text})


@pytest.mark.parametrize("role", ["owner", "admin", "editor"])
def test_editors_and_above_get_a_proposal_with_its_validation_report(
    client: TestClient, setup: Setup, role: str
) -> None:
    setup.provider.enqueue(PROPOSAL)

    response = generate(client, setup, role)

    assert response.status_code == 200, response.text
    body = response.json()
    assert [n["type"] for n in body["graph"]["nodes"]] == ["trigger.manual", "agent.llm"]
    assert body["validation"]["valid"] is True
    assert body["validation"]["error_count"] == 0
    assert [e["node_id"] for e in body["explanations"]] == ["start", "ask"]
    assert body["warnings"] == []
    assert body["clarification_questions"] == []


def test_the_proposal_is_never_saved(client: TestClient, setup: Setup) -> None:
    setup.provider.enqueue(PROPOSAL)
    before = client.get(f"/organizations/{setup.org}/workflows", headers=setup.headers["owner"])

    assert generate(client, setup, "editor").status_code == 200

    after = client.get(f"/organizations/{setup.org}/workflows", headers=setup.headers["owner"])
    assert after.json() == before.json() == []


def test_viewers_are_denied_and_the_model_is_never_called(client: TestClient, setup: Setup) -> None:
    setup.provider.enqueue(PROPOSAL)

    response = generate(client, setup, "viewer")

    assert response.status_code == 403
    assert setup.provider.requests == []


def test_unauthenticated_requests_are_rejected(client: TestClient, setup: Setup) -> None:
    response = client.post(setup.url(), json={"description": "anything"})

    assert response.status_code == 401
    assert setup.provider.requests == []


def test_another_organizations_id_is_not_found(client: TestClient, setup: Setup) -> None:
    setup.provider.enqueue(PROPOSAL)

    response = client.post(
        setup.url(setup.other_org), headers=setup.headers["editor"], json={"description": "x"}
    )
    unknown = client.post(
        setup.url(uuid.uuid4()), headers=setup.headers["editor"], json={"description": "x"}
    )

    assert (response.status_code, unknown.status_code) == (404, 404)
    assert setup.provider.requests == []


@pytest.mark.parametrize(
    "body", [{}, {"description": ""}, {"description": "   "}, {"description": "x" * 4001}]
)
def test_invalid_descriptions_are_unprocessable(
    client: TestClient, setup: Setup, body: dict[str, Any]
) -> None:
    response = client.post(setup.url(), headers=setup.headers["editor"], json=body)

    assert response.status_code == 422
    assert setup.provider.requests == []


def test_a_model_that_answers_garbage_gives_a_clean_502(client: TestClient, setup: Setup) -> None:
    setup.provider.enqueue("sk-SECRET definitely not json")

    response = generate(client, setup, "editor")

    assert response.status_code == 502
    assert "SECRET" not in response.text
    assert "Traceback" not in response.text


def test_an_unconfigured_provider_gives_a_clear_503(client: TestClient, setup: Setup) -> None:
    app = client.app
    del app.dependency_overrides[get_llm_provider]  # type: ignore[attr-defined]
    app.dependency_overrides[get_llm_settings] = lambda: OpenAISettings(  # type: ignore[attr-defined]
        _env_file=None, openai_api_key=None
    )

    response = generate(client, setup, "editor")

    assert response.status_code == 503
    assert "LLM provider" in response.json()["detail"]
    assert "Traceback" not in response.text


def test_authorization_is_checked_before_provider_configuration_is_revealed(
    client: TestClient, setup: Setup
) -> None:
    app = client.app
    del app.dependency_overrides[get_llm_provider]  # type: ignore[attr-defined]
    app.dependency_overrides[get_llm_settings] = lambda: OpenAISettings(  # type: ignore[attr-defined]
        _env_file=None, openai_api_key=None
    )

    assert generate(client, setup, "viewer").status_code == 403
