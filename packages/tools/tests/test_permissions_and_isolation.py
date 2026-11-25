"""Seam 2: organization grants, execution-level authorization, no cross-organization use."""

import pytest
from pydantic import BaseModel
from tool_support import ORG_A, ORG_B, EchoInput, EchoOutput, echo_spec, identity, make_rig

from agentflow_integrations import MockMailConnector, TokenSet
from agentflow_tools import (
    ConnectionUnavailableError,
    InMemoryConnectionResolver,
    ToolContext,
    ToolPermissionError,
    ToolRequest,
    ToolSpec,
)

pytestmark = pytest.mark.anyio


def _tokens() -> TokenSet:
    import datetime as dt

    return TokenSet("secret-access", "secret-refresh", dt.datetime(2099, 1, 1, tzinfo=dt.UTC))


async def test_a_tool_the_organization_has_not_been_granted_is_denied() -> None:
    rig = make_rig(echo_spec(), granted={})

    with pytest.raises(ToolPermissionError):
        await rig.runner.run(rig.request("test.echo", {"message": "hi"}))


async def test_grants_are_per_organization() -> None:
    rig = make_rig(echo_spec(), granted={ORG_A: {"test.echo"}})

    assert await rig.runner.run(rig.request("test.echo", {"message": "a"}, ORG_A)) == {
        "echoed": "a"
    }
    with pytest.raises(ToolPermissionError):
        await rig.runner.run(rig.request("test.echo", {"message": "b"}, ORG_B))


async def test_revoking_a_grant_takes_effect_immediately() -> None:
    rig = make_rig(echo_spec())
    await rig.runner.run(rig.request("test.echo", {"message": "ok"}))

    rig.permissions.revoke(ORG_A, "test.echo")

    with pytest.raises(ToolPermissionError):
        await rig.runner.run(rig.request("test.echo", {"message": "again"}))


async def test_execution_authorization_limits_tools_even_when_the_organization_granted_them() -> (
    None
):
    rig = make_rig(
        echo_spec(), echo_spec("test.other"), granted={ORG_A: {"test.echo", "test.other"}}
    )
    only_echo = identity(authorized=frozenset({"test.echo"}))

    allowed = await rig.runner.run(ToolRequest("test.echo", {"message": "x"}, only_echo))
    with pytest.raises(ToolPermissionError):
        await rig.runner.run(ToolRequest("test.other", {"message": "x"}, only_echo))

    assert allowed == {"echoed": "x"}


async def test_a_denied_call_never_reaches_the_handler() -> None:
    called: list[BaseModel] = []

    async def handler(ctx: ToolContext, data: BaseModel) -> BaseModel:
        called.append(data)
        return EchoOutput(echoed="x")

    spec = ToolSpec("test.guarded", "d", EchoInput, EchoOutput, handler)
    rig = make_rig(spec, granted={})

    with pytest.raises(ToolPermissionError):
        await rig.runner.run(rig.request("test.guarded", {"message": "x"}))

    assert called == []


async def test_a_connection_of_another_organization_cannot_be_used() -> None:
    seen: list[str] = []

    async def handler(ctx: ToolContext, data: BaseModel) -> BaseModel:
        assert ctx.connection is not None
        seen.append(ctx.connection.connection_id)
        return EchoOutput(echoed="ok")

    spec = ToolSpec("test.mailish", "d", EchoInput, EchoOutput, handler, connection_kind="mail")
    resolver = InMemoryConnectionResolver()
    resolver.add(ORG_B, "conn-b", MockMailConnector(), _tokens())
    resolver.add(ORG_A, "conn-a", MockMailConnector(), _tokens())
    rig = make_rig(
        spec, granted={ORG_A: {"test.mailish"}, ORG_B: {"test.mailish"}}, connections=resolver
    )

    with pytest.raises(ConnectionUnavailableError):
        await rig.runner.run(rig.request("test.mailish", {"message": "x"}, connection_id="conn-b"))
    own = await rig.runner.run(
        rig.request("test.mailish", {"message": "x"}, connection_id="conn-a")
    )

    assert seen == ["conn-a"]
    assert own == {"echoed": "ok"}


async def test_a_tool_that_needs_a_connection_refuses_to_run_without_one() -> None:
    async def handler(ctx: ToolContext, data: BaseModel) -> BaseModel:
        raise AssertionError("must not run")

    spec = ToolSpec("test.mailish", "d", EchoInput, EchoOutput, handler, connection_kind="mail")
    rig = make_rig(spec, connections=InMemoryConnectionResolver())

    with pytest.raises(ConnectionUnavailableError):
        await rig.runner.run(rig.request("test.mailish", {"message": "x"}))


async def test_a_connection_of_the_wrong_provider_is_refused() -> None:
    async def handler(ctx: ToolContext, data: BaseModel) -> BaseModel:
        raise AssertionError("must not run")

    spec = ToolSpec("test.mailish", "d", EchoInput, EchoOutput, handler, connection_kind="calendar")
    resolver = InMemoryConnectionResolver()
    resolver.add(
        ORG_A, "conn-a", MockMailConnector(), _tokens()
    )  # a mail connection, not a calendar one
    rig = make_rig(spec, connections=resolver)

    with pytest.raises(ConnectionUnavailableError):
        await rig.runner.run(rig.request("test.mailish", {"message": "x"}, connection_id="conn-a"))
