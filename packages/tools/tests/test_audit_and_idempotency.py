"""Seam 4: every invocation is audited (allowed, denied, failed), idempotency, approval flag."""

import asyncio
import uuid
from typing import Any

import httpx
import pytest
from pydantic import BaseModel
from tool_support import ORG_A, ORG_B, EchoInput, EchoOutput, FakeResolver, echo_spec, make_rig

from agentflow_tools import (
    ApprovalGrant,
    ApprovalRequiredError,
    AuditEntry,
    IdempotencyConflictError,
    ToolContext,
    ToolError,
    ToolSpec,
    arguments_digest,
)
from agentflow_tools.http_tool import HttpPolicy, http_request_tool

pytestmark = pytest.mark.anyio


class CountingTool:
    """A side-effecting tool: every real execution increments ``calls``."""

    def __init__(self, **options: Any) -> None:  # noqa: ANN401
        self.calls = 0
        outer = self

        async def handler(context: ToolContext, data: BaseModel) -> BaseModel:
            outer.calls += 1
            return EchoOutput(echoed=f"run-{outer.calls}")

        self.spec = ToolSpec(
            "test.send", "d", EchoInput, EchoOutput, handler, side_effects="write", **options
        )


def _only(entries: list[AuditEntry]) -> AuditEntry:
    assert len(entries) == 1
    return entries[0]


async def test_a_successful_call_is_audited_with_who_what_and_how_long() -> None:
    rig = make_rig(echo_spec())

    await rig.runner.run(rig.request("test.echo", {"message": "hi"}))

    entry = _only(rig.audit.entries)
    assert (entry.outcome, entry.tool, entry.organization_id) == ("succeeded", "test.echo", ORG_A)
    assert entry.execution_id is not None
    assert entry.node_id == "node-1"
    assert entry.duration_ms is not None and entry.duration_ms >= 0
    assert entry.arguments == {"message": "hi"}


async def test_a_denied_call_is_audited_with_the_reason() -> None:
    rig = make_rig(echo_spec(), granted={})

    with pytest.raises(ToolError):
        await rig.runner.run(rig.request("test.echo", {"message": "hi"}))

    entry = _only(rig.audit.entries)
    assert entry.outcome == "denied"
    assert entry.reason is not None and "not enabled" in entry.reason


async def test_an_unknown_tool_is_audited_as_denied() -> None:
    rig = make_rig(echo_spec())

    with pytest.raises(ToolError):
        await rig.runner.run(rig.request("shell.exec", {"command": "ls"}))

    assert _only(rig.audit.entries).outcome == "denied"


async def test_invalid_input_and_handler_errors_are_audited_as_failed() -> None:
    async def boom(ctx: ToolContext, data: BaseModel) -> BaseModel:
        raise RuntimeError("database says token=abc123supersecret")

    rig = make_rig(echo_spec(), ToolSpec("test.boom", "d", EchoInput, EchoOutput, boom))

    with pytest.raises(ToolError):
        await rig.runner.run(rig.request("test.echo", {"wrong": 1}))
    with pytest.raises(ToolError) as caught:
        await rig.runner.run(rig.request("test.boom", {"message": "x"}))

    assert [e.outcome for e in rig.audit.entries] == ["failed", "failed"]
    assert "abc123supersecret" not in str(caught.value)
    assert all("abc123supersecret" not in (e.reason or "") for e in rig.audit.entries)


async def test_a_timeout_is_audited_as_timed_out() -> None:
    async def slow(ctx: ToolContext, data: BaseModel) -> BaseModel:
        await asyncio.sleep(5)
        return EchoOutput(echoed="late")

    rig = make_rig(ToolSpec("test.slow", "d", EchoInput, EchoOutput, slow, timeout_seconds=0.05))

    with pytest.raises(ToolError):
        await rig.runner.run(rig.request("test.slow", {"message": "x"}))

    assert _only(rig.audit.entries).outcome == "timed_out"


async def test_credentials_are_redacted_from_the_audit_trail() -> None:
    rig = make_rig(ToolSpec("test.any", "d", AnyInput, EchoOutput, _echo_any))
    arguments = {
        "headers": {"Authorization": "Bearer abcdefgh12345678", "X-Api-Key": "k-9999999"},
        "url": "https://api.example.com/?access_token=tok123456&page=2",
        "note": "ordinary text",
    }

    await rig.runner.run(rig.request("test.any", arguments))

    recorded = _only(rig.audit.entries).arguments
    flat = str(recorded)
    assert "abcdefgh12345678" not in flat
    assert "k-9999999" not in flat
    assert "tok123456" not in flat
    assert recorded["note"] == "ordinary text"
    assert "page=2" in recorded["url"]


async def test_an_audit_trail_that_cannot_be_written_fails_the_call() -> None:
    rig = make_rig(echo_spec())

    async def broken(entry: AuditEntry) -> None:
        raise OSError("audit database down")

    rig.audit.record = broken  # type: ignore[method-assign]

    with pytest.raises(ToolError):
        await rig.runner.run(rig.request("test.echo", {"message": "hi"}))


# --- idempotency -----------------------------------------------------------------------------


async def test_repeating_an_idempotent_call_with_the_same_key_repeats_no_side_effect() -> None:
    tool = CountingTool(idempotent=True)
    rig = make_rig(tool.spec)

    first = await rig.runner.run(rig.request("test.send", {"message": "a"}, idempotency_key="k1"))
    second = await rig.runner.run(rig.request("test.send", {"message": "a"}, idempotency_key="k1"))

    assert tool.calls == 1
    assert first == second == {"echoed": "run-1"}
    assert [e.outcome for e in rig.audit.entries] == ["succeeded", "replayed"]


async def test_reusing_a_key_with_different_arguments_is_a_conflict() -> None:
    tool = CountingTool(idempotent=True)
    rig = make_rig(tool.spec)
    await rig.runner.run(rig.request("test.send", {"message": "a"}, idempotency_key="k1"))

    with pytest.raises(IdempotencyConflictError):
        await rig.runner.run(rig.request("test.send", {"message": "b"}, idempotency_key="k1"))

    assert tool.calls == 1


async def test_idempotency_keys_are_scoped_to_the_organization() -> None:
    tool = CountingTool(idempotent=True)
    rig = make_rig(tool.spec, granted={ORG_A: {"test.send"}, ORG_B: {"test.send"}})

    a = await rig.runner.run(rig.request("test.send", {"message": "a"}, ORG_A, idempotency_key="k"))
    b = await rig.runner.run(rig.request("test.send", {"message": "a"}, ORG_B, idempotency_key="k"))

    assert tool.calls == 2
    assert a != b


async def test_a_failed_call_is_not_remembered_so_a_retry_runs_again() -> None:
    attempts = 0

    async def flaky(ctx: ToolContext, data: BaseModel) -> BaseModel:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("transient")
        return EchoOutput(echoed="ok")

    rig = make_rig(ToolSpec("test.flaky", "d", EchoInput, EchoOutput, flaky, idempotent=True))

    with pytest.raises(ToolError):
        await rig.runner.run(rig.request("test.flaky", {"message": "x"}, idempotency_key="k"))
    result = await rig.runner.run(rig.request("test.flaky", {"message": "x"}, idempotency_key="k"))

    assert result == {"echoed": "ok"}
    assert attempts == 2


async def test_tools_that_are_not_idempotent_ignore_the_key_and_calls_without_key_always_run() -> (
    None
):
    plain = CountingTool()
    rig = make_rig(plain.spec)
    await rig.runner.run(rig.request("test.send", {"message": "a"}, idempotency_key="k"))
    await rig.runner.run(rig.request("test.send", {"message": "a"}, idempotency_key="k"))
    assert plain.calls == 2

    keyed = CountingTool(idempotent=True)
    rig2 = make_rig(keyed.spec)
    await rig2.runner.run(rig2.request("test.send", {"message": "a"}))
    await rig2.runner.run(rig2.request("test.send", {"message": "a"}))
    assert keyed.calls == 2


# --- approval flag (the approval mechanism itself is ADR-014) -------------------------------


async def test_sensitive_tools_are_flagged_and_refused_without_an_approval_grant() -> None:
    tool = CountingTool(requires_approval=True)
    rig = make_rig(tool.spec)

    assert rig.registry.describe("test.send").requires_approval is True
    with pytest.raises(ApprovalRequiredError):
        await rig.runner.run(rig.request("test.send", {"message": "a"}))

    assert tool.calls == 0
    assert _only(rig.audit.entries).outcome == "denied"


async def test_a_grant_the_verifier_rejects_does_not_unlock_the_tool() -> None:
    tool = CountingTool(requires_approval=True)
    rig = make_rig(tool.spec)  # default verifier rejects every grant until ADR-014

    with pytest.raises(ApprovalRequiredError):
        await rig.runner.run(
            rig.request("test.send", {"message": "a"}, approval=ApprovalGrant("any-token"))
        )

    assert tool.calls == 0


class _Verifier:
    def __init__(self, approved: dict[str, str]) -> None:
        self.approved = approved  # token -> arguments digest it was issued for

    async def verify(
        self,
        organization_id: uuid.UUID,
        grant: ApprovalGrant,
        tool: str,
        arguments_digest: str,
        execution_id: uuid.UUID | None,
    ) -> bool:
        return self.approved.get(grant.token) == arguments_digest


async def test_a_valid_grant_runs_the_tool_but_only_for_the_approved_arguments() -> None:
    tool = CountingTool(requires_approval=True)
    approved_digest = arguments_digest("test.send", {"message": "approved text"})
    rig = make_rig(tool.spec, approvals=_Verifier({"tok-1": approved_digest}))

    ok = await rig.runner.run(
        rig.request("test.send", {"message": "approved text"}, approval=ApprovalGrant("tok-1"))
    )
    with pytest.raises(ApprovalRequiredError):
        await rig.runner.run(
            rig.request("test.send", {"message": "something else"}, approval=ApprovalGrant("tok-1"))
        )

    assert ok == {"echoed": "run-1"}
    assert tool.calls == 1


async def test_http_writes_need_approval_but_reads_do_not() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, text="ok")

    spec = http_request_tool(
        HttpPolicy(allowed_hosts=frozenset({"api.example.com"})),
        resolver=FakeResolver({"api.example.com": ["93.184.216.34"]}),
        transport=httpx.MockTransport(handler),
    )
    rig = make_rig(spec, granted={ORG_A: {"http.request"}})
    url = "https://api.example.com/items"

    await rig.runner.run(rig.request("http.request", {"method": "GET", "url": url}))
    with pytest.raises(ApprovalRequiredError):
        await rig.runner.run(
            rig.request("http.request", {"method": "POST", "url": url, "body": "{}"})
        )

    assert [r.method for r in requests] == ["GET"]


class AnyInput(BaseModel):
    headers: dict[str, str]
    url: str
    note: str


async def _echo_any(ctx: ToolContext, data: BaseModel) -> BaseModel:
    return EchoOutput(echoed="ok")


class _SingleUseVerifier:
    """Like the Postgres verifier: a successful verify consumes the grant."""

    def __init__(self, token: str, digest: str) -> None:
        self.token, self.digest, self.used = token, digest, False

    async def verify(
        self,
        organization_id: uuid.UUID,
        grant: ApprovalGrant,
        tool: str,
        arguments_digest: str,
        execution_id: uuid.UUID | None,
    ) -> bool:
        if self.used or grant.token != self.token or arguments_digest != self.digest:
            return False
        self.used = True
        return True


async def test_a_retry_after_a_crash_replays_the_stored_result_of_an_approved_call() -> None:
    """The approved write ran and its result was stored, then the worker died before the
    activity completed. Temporal retries with the same key and the (now consumed) grant: the
    side effect must not repeat and the node must not fail."""
    tool = CountingTool(requires_approval=True, idempotent=True)
    arguments = {"message": "approved text"}
    verifier = _SingleUseVerifier("tok-1", arguments_digest("test.send", arguments))
    rig = make_rig(tool.spec, approvals=verifier)
    request = rig.request(
        "test.send", arguments, approval=ApprovalGrant("tok-1"), idempotency_key="exec:n1"
    )

    await rig.runner.run(request)  # the result is lost with the crashed worker
    retried = await rig.runner.run(request)

    assert retried == {"echoed": "run-1"}
    assert tool.calls == 1
