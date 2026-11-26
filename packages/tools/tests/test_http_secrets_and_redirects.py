"""Seam 3/4: secrets in HTTP headers and bodies never reach the audit trail or the stored result,
and a redirect to another host does not carry the body or non-safe headers along."""

import uuid
from typing import Any

import httpx
import pytest
from tool_support import ORG_A, FakeResolver, make_rig

from agentflow_tools import ApprovalGrant
from agentflow_tools.http_tool import HttpPolicy, http_request_tool

pytestmark = pytest.mark.anyio

PUBLIC = "93.184.216.34"
HOSTS = frozenset({"api.example.com", "*.partner.test"})
SECRET_HEADERS = {
    "X-Auth": "xauth-value-111",
    "X-Session": "session-value-222",
    "X-Amz-Security-Token": "amz-value-333",
    "Proxy-Thing": "proxy-value-444",
    "Content-Type": "application/json",
}


class AllowAll:
    async def verify(
        self,
        organization_id: uuid.UUID,
        grant: ApprovalGrant,
        tool: str,
        arguments_digest: str,
        execution_id: uuid.UUID | None,
    ) -> bool:
        return True


def _rig(handler: Any) -> tuple[Any, list[httpx.Request]]:  # noqa: ANN401
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)  # type: ignore[no-any-return]

    spec = http_request_tool(
        HttpPolicy(allowed_hosts=HOSTS),
        resolver=FakeResolver({}, default=[PUBLIC]),
        transport=httpx.MockTransport(record),
    )
    rig = make_rig(spec, granted={ORG_A: {"http.request"}}, approvals=AllowAll())
    return rig, seen


async def test_secret_bearing_headers_and_body_fields_are_not_audited() -> None:
    rig, _ = _rig(lambda r: httpx.Response(200, text="ok"))
    arguments = {
        "method": "POST",
        "url": "https://api.example.com/v1",
        "headers": SECRET_HEADERS,
        "body": '{"user": "ann", "password": "hunter2-body-555", "note": "hello"}',
    }

    await rig.runner.run(rig.request("http.request", arguments, approval=ApprovalGrant("g")))

    audited = str(rig.audit.entries[0].arguments)
    for leaked in ("xauth-value-111", "session-value-222", "amz-value-333", "proxy-value-444"):
        assert leaked not in audited
    assert "hunter2-body-555" not in audited
    assert rig.audit.entries[0].arguments["headers"]["Content-Type"] == "application/json"
    assert "hello" in audited  # ordinary content stays readable


async def test_the_stored_idempotent_result_does_not_keep_secrets_from_the_response() -> None:
    body = '{"access_token": "tok-response-666", "message": "created"}'
    rig, _ = _rig(lambda r: httpx.Response(200, text=body))
    request = rig.request(
        "http.request",
        {"method": "GET", "url": "https://api.example.com/v1"},
        idempotency_key="exec:n1",
    )

    await rig.runner.run(request)
    replayed = await rig.runner.run(request)  # served from the stored record

    assert "tok-response-666" not in str(replayed)
    assert "created" in replayed["body_text"]


async def test_a_cross_host_redirect_drops_the_body_and_non_safe_headers() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers["host"] == "api.example.com":
            return httpx.Response(307, headers={"location": "https://eu.partner.test/final"})
        return httpx.Response(200, text="done")

    rig, seen = _rig(handler)
    arguments = {
        "method": "POST",
        "url": "https://api.example.com/v1",
        "headers": SECRET_HEADERS,
        "body": "payload-with-private-data",
    }

    await rig.runner.run(rig.request("http.request", arguments, approval=ApprovalGrant("g")))

    first, second = seen
    assert first.content == b"payload-with-private-data"
    assert second.headers["host"] == "eu.partner.test"
    assert second.content == b""  # the body is not forwarded to another host
    forwarded = {name.lower() for name in second.headers}
    assert not forwarded & {"x-auth", "x-session", "x-amz-security-token", "proxy-thing"}
    assert second.headers["content-type"] == "application/json"  # safe headers stay


async def test_a_redirect_within_the_same_host_keeps_body_and_headers_for_307() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1":
            return httpx.Response(307, headers={"location": "https://api.example.com/v2"})
        return httpx.Response(200, text="done")

    rig, seen = _rig(handler)
    arguments = {
        "method": "POST",
        "url": "https://api.example.com/v1",
        "headers": {"X-Auth": "keep-me"},
        "body": "payload",
    }

    await rig.runner.run(rig.request("http.request", arguments, approval=ApprovalGrant("g")))

    assert seen[1].content == b"payload"
    assert seen[1].headers["x-auth"] == "keep-me"
