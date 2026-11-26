"""ADR-031 separation rule in the tool layer: Private and Egress labels, the pure agent check, the
Owner/Admin override that forces an Approval on every egress call, and fail-closed audit."""

import uuid
from typing import Any

import pytest
from tool_support import ORG_A, builtin_rig, echo_spec, identity, make_rig

from agentflow_agents import ToolCall
from agentflow_tools import (
    ApprovalGrant,
    ApprovalRequiredError,
    RegistryToolGateway,
    ToolExecutionError,
    ToolSpec,
)
from agentflow_tools.errors import PrivateDataEgressBlocked
from agentflow_tools.separation import check_agent_tool_separation, require_separation

pytestmark = pytest.mark.anyio


def _private() -> ToolSpec:
    return echo_spec("test.mailbox", private_data=True)


def _egress() -> ToolSpec:
    return echo_spec("test.web", egress=True)


def _plain() -> ToolSpec:
    return echo_spec("test.plain")


class _Approves:
    def __init__(self) -> None:
        self.calls = 0

    async def verify(
        self,
        organization_id: uuid.UUID,
        grant: ApprovalGrant,
        tool: str,
        arguments_digest: str,
        execution_id: uuid.UUID | None,
    ) -> bool:
        self.calls += 1
        return True


# --- labels in the spec ----------------------------------------------------------------------


def test_labels_default_to_false_so_existing_tools_are_unchanged() -> None:
    spec = _plain()
    assert spec.private_data is False and spec.egress is False


def test_descriptors_carry_the_labels_and_content_trust() -> None:
    rig = make_rig(_private(), _egress(), _plain())
    described = {d.name: d for d in rig.registry.describe_all()}
    assert described["test.mailbox"].private_data and not described["test.mailbox"].egress
    assert described["test.web"].egress and not described["test.web"].private_data
    assert not described["test.plain"].private_data and not described["test.plain"].egress
    assert all(d.content_trust == "untrusted" for d in described.values())


def test_the_validator_view_of_the_registry_carries_the_labels() -> None:
    from agentflow_tools.validation import tool_infos

    rig = builtin_rig()
    infos = {i.name: i for i in tool_infos(rig.registry, rig.registry.names())}
    assert infos["email.search"].private_data and not infos["email.search"].egress
    assert infos["http.request"].egress and not infos["http.request"].private_data
    assert not infos["text.transform"].egress and not infos["text.transform"].private_data


def test_builtin_tools_declare_private_data_and_egress() -> None:
    described = {d.name: d for d in builtin_rig().registry.describe_all()}
    assert {n for n, d in described.items() if d.private_data} == {
        "mailbox.read",
        "email.search",
        "email.summarize",
        "calendar.lookup",
        "memory.read",  # ADR-026: persistent memory is Private Data
    }
    assert {n for n, d in described.items() if d.egress} == {
        "http.request",
        "web.fetch",
        "web.search",
    }


# --- the pure agent check ---------------------------------------------------------------------


def test_one_agent_cannot_hold_a_private_data_tool_and_an_egress_tool() -> None:
    decision = check_agent_tool_separation([_private(), _egress()], override=False)
    assert decision.allowed is False
    assert decision.private_tools == ("test.mailbox",)
    assert decision.egress_tools == ("test.web",)
    assert decision.force_egress_approval is False
    assert decision.reason is not None and "override" in decision.reason


def test_the_override_allows_it_and_forces_approval_on_egress() -> None:
    decision = check_agent_tool_separation([_private(), _egress()], override=True)
    assert decision.allowed is True
    assert decision.force_egress_approval is True


@pytest.mark.parametrize("override", [False, True])
def test_either_kind_alone_is_fine_and_forces_nothing(override: bool) -> None:
    for tools in ([_private(), _plain()], [_egress(), _plain()], [_plain()], []):
        decision = check_agent_tool_separation(tools, override=override)
        assert decision.allowed is True
        assert decision.force_egress_approval is False


def test_a_delegation_chain_is_checked_as_one_agent() -> None:
    supervisor_tools = [_private()]
    delegate_tools = [_egress()]
    chain = [*supervisor_tools, *delegate_tools]
    assert check_agent_tool_separation(supervisor_tools, override=False).allowed
    assert check_agent_tool_separation(delegate_tools, override=False).allowed
    assert not check_agent_tool_separation(chain, override=False).allowed


def test_descriptors_work_too() -> None:
    rig = make_rig(_private(), _egress())
    assert not check_agent_tool_separation(rig.registry.describe_all(), override=False).allowed


def test_require_separation_raises_the_typed_error_without_content() -> None:
    with pytest.raises(PrivateDataEgressBlocked) as info:
        require_separation([_private(), _egress()], override=False)
    assert str(info.value) == "Private data cannot be sent to this tool."
    assert require_separation([_private(), _egress()], override=True).allowed


# --- the override in the tool runner ----------------------------------------------------------


async def test_without_the_override_an_egress_tool_runs_normally() -> None:
    rig = make_rig(_egress())
    out = await rig.runner.run(rig.request("test.web", {"message": "q"}))
    assert out == {"echoed": "q"}


async def test_with_the_override_every_egress_call_needs_an_approval() -> None:
    rig = make_rig(_egress())
    request = rig.request("test.web", {"message": "q"}, force_egress_approval=True)

    assert await rig.runner.needs_approval(request) is True
    with pytest.raises(ApprovalRequiredError):
        await rig.runner.run(request)  # the default verifier rejects everything (ADR-014 stub)
    assert [e.outcome for e in rig.audit.entries] == ["denied"]


async def test_with_the_override_a_valid_approval_lets_the_egress_call_through() -> None:
    verifier = _Approves()
    rig = make_rig(_egress(), approvals=verifier)
    request = rig.request(
        "test.web", {"message": "q"}, force_egress_approval=True, approval=ApprovalGrant("g")
    )
    assert (await rig.runner.run(request)) == {"echoed": "q"}
    assert verifier.calls == 1


async def test_the_override_does_not_add_approvals_to_non_egress_tools() -> None:
    rig = make_rig(_plain())
    request = rig.request("test.plain", {"message": "q"}, force_egress_approval=True)
    assert await rig.runner.needs_approval(request) is False
    assert await rig.runner.run(request) == {"echoed": "q"}


async def test_the_gateway_forces_approval_for_an_agent_with_the_override() -> None:
    rig = make_rig(_egress())
    gateway = RegistryToolGateway(rig.runner, identity(ORG_A), force_egress_approval=True)
    with pytest.raises(ApprovalRequiredError):
        await gateway.invoke("agent", ToolCall(tool="test.web", arguments={"message": "q"}))
    plain = RegistryToolGateway(rig.runner, identity(ORG_A))
    assert await plain.invoke("agent", ToolCall(tool="test.web", arguments={"message": "q"}))


# --- fail closed ------------------------------------------------------------------------------


class _Explodes:
    def __str__(self) -> str:
        raise RuntimeError("boom")


async def test_a_redaction_failure_drops_the_audit_record_and_fails_the_call() -> None:
    rig = make_rig(echo_spec())
    bad: dict[str, Any] = {"message": _Explodes()}
    with pytest.raises(ToolExecutionError) as info:
        await rig.runner.record(rig.request("test.echo", bad), "denied")
    assert "logging error" in str(info.value)
    assert rig.audit.entries == []
