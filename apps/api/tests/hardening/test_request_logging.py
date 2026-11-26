"""The API logs one structured line per request with its trace id and never logs secrets."""

import io
import json
import logging
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from agentflow_execution.json_logging import configure_logging
from app.api.dependencies import get_settings
from app.core.config import Settings
from app.main import create_app

TRACE = "abcdefabcdefabcdefabcdefabcdefab"


@pytest.fixture
def stream() -> Iterator[io.StringIO]:
    out = io.StringIO()
    configure_logging(service="agentflow-api", level="INFO", stream=out)
    yield out
    logging.getLogger().handlers.clear()


@pytest.fixture
def client() -> TestClient:
    settings = Settings(_env_file=None, database_url=None)
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app)


def access_lines(stream: io.StringIO) -> list[dict[str, object]]:
    lines = [json.loads(line) for line in stream.getvalue().splitlines()]
    return [line for line in lines if line["logger"] == "agentflow.api.access"]


def test_a_request_produces_one_access_line_with_method_path_status_and_duration(
    client: TestClient, stream: io.StringIO
) -> None:
    client.get("/health")

    (line,) = access_lines(stream)
    assert line["method"] == "GET"
    assert line["path"] == "/health"
    assert line["status"] == 200
    assert isinstance(line["duration_ms"], (int, float))


def test_the_callers_trace_id_is_used_in_the_log_and_echoed(
    client: TestClient, stream: io.StringIO
) -> None:
    response = client.get("/health", headers={"X-Trace-Id": TRACE})

    (line,) = access_lines(stream)
    assert line["trace_id"] == TRACE
    assert response.headers["x-trace-id"] == TRACE


def test_a_malformed_trace_id_is_replaced_by_a_fresh_one(
    client: TestClient, stream: io.StringIO
) -> None:
    response = client.get("/health", headers={"X-Trace-Id": "not valid\tat all"})

    (line,) = access_lines(stream)
    assert line["trace_id"] == response.headers["x-trace-id"]
    assert len(str(line["trace_id"])) == 32


def test_every_response_has_a_trace_id_header(client: TestClient) -> None:
    assert len(client.get("/nope").headers["x-trace-id"]) == 32


def test_query_strings_and_credentials_never_reach_the_logs(
    client: TestClient, stream: io.StringIO
) -> None:
    client.get(
        "/integrations/gmail/callback?state=OAUTH-STATE-SECRET&code=AUTH-CODE-SECRET",
        headers={"Authorization": "Bearer eyJhbGciOi.payload.signature", "Cookie": "af=COOKIE"},
    )

    text = stream.getvalue()
    for leaked in ("OAUTH-STATE-SECRET", "AUTH-CODE-SECRET", "eyJhbGciOi", "COOKIE"):
        assert leaked not in text
    assert access_lines(stream)[0]["path"] == "/integrations/gmail/callback"


def test_unhandled_errors_are_logged_with_the_trace_id_but_answer_a_generic_500(
    stream: io.StringIO,
) -> None:
    settings = Settings(_env_file=None, database_url=None)
    app = create_app(settings)

    @app.get("/boom")
    def boom() -> None:
        raise RuntimeError("internal detail password=hunter2")

    response = TestClient(app, raise_server_exceptions=False).get(
        "/boom", headers={"X-Trace-Id": TRACE}
    )

    assert response.status_code == 500
    assert "hunter2" not in response.text and "internal detail" not in response.text
    assert response.headers["x-trace-id"] == TRACE
    assert "hunter2" not in stream.getvalue()
    assert any(
        line["level"] == "ERROR" and line["trace_id"] == TRACE
        for line in (json.loads(raw) for raw in stream.getvalue().splitlines())
    )
