"""ADR-033 end to end, on real Postgres with a fake Google and the real workflow engine.

An Admin configures the organization's Google app (fake values, no environment credentials) ->
Alice connects her own Gmail through the fake connector flow -> Bob cannot use her connection (the
validate endpoint refuses it and a run Bob starts is refused before anything executes) -> Alice's
workflow with ``mailbox.read`` validates, runs through the worker and returns her messages.
Google is never contacted: every call goes to ``FakeGoogle``.
"""

import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest
from auth_helpers import login_headers
from cryptography.fernet import Fernet
from db_support import TEST_SIGNING_KEY, TEST_WEBHOOK_SECRET, Builder, FakeClock
from execution_support import edge, graph, node, trigger
from fake_google import FakeGoogle
from fastapi import FastAPI
from fastapi.testclient import TestClient
from integration_helpers import enroll
from pg_fixtures import engine, store, throwaway_database  # noqa: F401
from pydantic import SecretStr
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session
from temporalio.client import WorkflowFailureError
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from agentflow_execution import (
    ExecutionRequest,
    ExecutionResult,
    start_execution,
    workflow_id_for,
)
from agentflow_integrations import CredentialCipher
from agentflow_llm import MockProvider
from agentflow_tools import BuiltinDependencies, ToolRunner, default_tool_registry
from app.api.dependencies import (
    get_clock,
    get_db_session,
    get_execution_dispatcher,
    get_http_client,
    get_settings,
)
from app.core.config import Settings
from app.main import create_app
from worker.postgres_store import PostgresExecutionStore
from worker.registry import default_registry
from worker.runtime import build_worker
from worker.tool_adapters import (
    PostgresAuditSink,
    PostgresConnectionResolver,
    PostgresIdempotencyStore,
    PostgresToolPermissions,
)

pytestmark = pytest.mark.anyio


@dataclass
class Dispatcher:
    started: list[ExecutionRequest] = field(default_factory=list)

    def start(self, request: ExecutionRequest) -> None:
        self.started.append(request)

    def cancel(self, workflow_id: str) -> bool:
        return True


@dataclass
class Rig:
    client: TestClient
    google: FakeGoogle
    dispatcher: Dispatcher
    cipher: CredentialCipher
    engine: Engine
    org: uuid.UUID
    headers: dict[str, dict[str, str]]

    def url(self, suffix: str) -> str:
        return f"/organizations/{self.org}{suffix}"


@pytest.fixture
def rig(engine: Engine, throwaway_database: Any) -> Iterator[Rig]:  # noqa: F811
    keys = f"e2e-key:{Fernet.generate_key().decode()}"
    settings = Settings(
        _env_file=None,
        environment="test",
        database_url=throwaway_database.render_as_string(hide_password=False),
        auth_signing_key=SecretStr(TEST_SIGNING_KEY),
        billing_webhook_secret=SecretStr(TEST_WEBHOOK_SECRET),
        encryption_keys=SecretStr(keys),
        google_client_id="",  # no environment credentials: only the organization's own app
        google_client_secret=None,
    )
    google, dispatcher, clock = FakeGoogle(), Dispatcher(), FakeClock()

    def session_per_request() -> Iterator[Session]:
        with Session(engine) as session:
            yield session

    app: FastAPI = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db_session] = session_per_request
    app.dependency_overrides[get_clock] = lambda: clock
    app.dependency_overrides[get_http_client] = lambda: google.client()
    app.dependency_overrides[get_execution_dispatcher] = lambda: dispatcher
    with TestClient(app) as client, Session(engine) as setup:
        build = Builder(setup)
        org = build.org()
        setup.commit()
        tag = uuid.uuid4().hex[:8]
        emails = {r: f"{r}-{tag}@example.com" for r in ("admin", "alice", "bob")}
        for role, name in (("admin", "admin"), ("editor", "alice"), ("editor", "bob")):
            enroll(client, build, org, emails[name], role)
        setup.commit()
        headers = {name: login_headers(client, email) for name, email in emails.items()}
        yield Rig(
            client, google, dispatcher, CredentialCipher.from_setting(keys), engine, org, headers
        )


def connect_gmail(rig: Rig, who: str) -> dict[str, Any]:
    started = rig.client.post(rig.url("/integrations/gmail/connect"), headers=rig.headers[who])
    assert started.status_code == 200, started.text
    state = started.json()["authorization_url"].split("state=")[1].split("&")[0]
    done = rig.client.get(
        "/integrations/gmail/callback", params={"state": state, "code": "good-code"}
    )
    assert done.status_code == 200, done.text
    body: dict[str, Any] = done.json()
    return body


def definition(connection_id: str) -> dict[str, Any]:
    return graph(
        [
            trigger(),
            node(
                "inbox",
                "action.tool",
                {
                    "tool": "mailbox.read",
                    "arguments": {"limit": 5, "unread_only": False},
                    "connection_id": connection_id,
                },
            ),
        ],
        [edge("start", "inbox")],
    )


async def run(engine: Engine, rig: Rig, request: ExecutionRequest) -> ExecutionResult | None:
    """Run one API-created execution through the real workflow with Postgres adapters."""
    runner = ToolRunner(
        default_tool_registry(BuiltinDependencies()),
        PostgresToolPermissions(engine),
        PostgresAuditSink(engine),
        idempotency=PostgresIdempotencyStore(engine),
        connections=PostgresConnectionResolver(
            engine,
            rig.cipher,
            {},
            http=rig.google.client(),  # the org's own Google app is used
        ),
    )
    async with await WorkflowEnvironment.start_time_skipping(
        data_converter=pydantic_data_converter
    ) as env:
        queue = f"e2e-{uuid.uuid4().hex}"
        worker: Worker = build_worker(
            env.client,
            queue,
            PostgresExecutionStore(engine),
            default_registry(MockProvider, tools=runner),
            tools=runner,
        )
        async with worker:
            await start_execution(env.client, request, task_queue=queue)
            handle = env.client.get_workflow_handle(
                workflow_id_for(request.execution_id), result_type=ExecutionResult
            )
            try:
                result: ExecutionResult = await handle.result()
            except WorkflowFailureError:
                return None
            return result


async def test_admin_configures_alice_connects_bob_is_refused_and_alice_reads_her_mail(
    rig: Rig, engine: Engine
) -> None:
    client, headers = rig.client, rig.headers
    rig.google.add_message("m1", subject="Quarterly report")
    rig.google.add_message("m2", subject="Lunch?")

    # 1. nobody can connect before an Admin configures the organization's Google app
    refused = client.post(rig.url("/integrations/gmail/connect"), headers=headers["alice"])
    assert refused.status_code == 503
    assert "Google app is not configured" in refused.json()["detail"]
    status = client.get(rig.url("/integrations/google-app"), headers=headers["alice"]).json()
    assert status["configured"] is False

    # 2. the Admin configures it once (fake values); the secret is write-only
    saved = client.put(
        rig.url("/integrations/google-app"),
        headers=headers["admin"],
        json={
            "client_id": "fake-client.apps.googleusercontent.com",
            "client_secret": "fake-secret-value",
            "public_base_url": "https://flow.acme.test",
        },
    )
    assert saved.status_code == 200
    assert "fake-secret-value" not in saved.text
    assert saved.json()["redirect_uri"] == "https://flow.acme.test/api/integrations/gmail/callback"
    assert (
        client.put(  # an editor cannot
            rig.url("/integrations/google-app"),
            headers=headers["alice"],
            json={"client_id": "x", "public_base_url": "https://x.test"},
        ).status_code
        == 403
    )

    # 3. Alice connects her own mailbox through the fake flow
    alice_conn = connect_gmail(rig, "alice")
    assert alice_conn["mine"] is True
    assert [
        r.form["client_id"]
        for r in rig.google.requests
        if r.form.get("grant_type") == "authorization_code"
    ] == ["fake-client.apps.googleusercontent.com"]  # the organization's app, not the environment

    # 4. an Admin enables the tool; Alice's workflow validates with HER connection
    assert client.put(rig.url("/tools/mailbox.read"), headers=headers["admin"]).status_code == 200
    project = client.post(rig.url("/projects"), headers=headers["alice"], json={"name": "p"}).json()
    workflow = client.post(
        rig.url("/workflows"),
        headers=headers["alice"],
        json={"project_id": project["id"], "name": "inbox"},
    ).json()["id"]
    body = {"definition": definition(alice_conn["id"])}
    mine = client.post(
        rig.url(f"/workflows/{workflow}/validate"), headers=headers["alice"], json=body
    )
    assert mine.json()["valid"] is True
    saved_version = client.post(
        rig.url(f"/workflows/{workflow}/versions"), headers=headers["alice"], json=body
    )
    assert saved_version.status_code == 201, saved_version.text

    # 5. Bob cannot use Alice's connection: validation refuses it ...
    bobs = client.post(
        rig.url(f"/workflows/{workflow}/validate"), headers=headers["bob"], json=body
    )
    assert [i["code"] for i in bobs.json()["issues"]] == ["MISSING_CREDENTIALS"]
    # ... and so does the admin
    admins = client.post(
        rig.url(f"/workflows/{workflow}/validate"), headers=headers["admin"], json=body
    )
    assert [i["code"] for i in admins.json()["issues"]] == ["MISSING_CREDENTIALS"]

    # ... and a run Bob starts of Alice's saved workflow is refused before anything executes
    bob_run = client.post(
        rig.url("/executions"), headers=headers["bob"], json={"workflow_id": workflow}
    )
    assert bob_run.status_code == 201, bob_run.text
    assert await run(engine, rig, rig.dispatcher.started[-1]) is None
    failed = client.get(rig.url(f"/executions/{bob_run.json()['id']}"), headers=headers["bob"])
    assert failed.json()["status"] == "FAILED"
    assert failed.json()["error"]["type"] == "WorkflowInvalid"
    gmail_calls_by_bob = [r for r in rig.google.requests if "/messages" in r.url]
    assert gmail_calls_by_bob == []  # Google was never asked for anyone's mail

    # 6. Alice's own run reads her mailbox through the fake connector
    alice_run = client.post(
        rig.url("/executions"), headers=headers["alice"], json={"workflow_id": workflow}
    )
    assert alice_run.status_code == 201, alice_run.text
    result = await run(engine, rig, rig.dispatcher.started[-1])
    assert result is not None and result.status == "COMPLETED"
    finished = client.get(
        rig.url(f"/executions/{alice_run.json()['id']}"), headers=headers["alice"]
    )
    assert finished.json()["status"] == "COMPLETED"
    with engine.connect() as conn:
        output = conn.execute(
            text(
                "select output from execution_steps where execution_id = :e and node_id = 'inbox'"
            ),
            {"e": alice_run.json()["id"]},
        ).scalar_one()
    assert sorted(m["message_id"] for m in output["messages"]) == ["m1", "m2"]
