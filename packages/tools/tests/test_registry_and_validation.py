"""Seam 1: registration through trusted code only, typed schemas, unknown tools, mocked tools."""

import pytest
from pydantic import BaseModel
from tool_support import ORG_A, EchoInput, EchoOutput, echo_spec, make_rig

from agentflow_tools import (
    DuplicateToolError,
    InvalidToolNameError,
    RegistryLockedError,
    ToolInputError,
    ToolOutputError,
    ToolRegistry,
    ToolSpec,
    UnknownToolError,
    mock_tool,
)

pytestmark = pytest.mark.anyio


def test_a_registered_tool_is_found_and_described_with_its_schemas() -> None:
    registry = ToolRegistry()
    registry.register(echo_spec(requires_approval=True, timeout_seconds=3))

    descriptor = registry.describe("test.echo")

    assert registry.names() == ["test.echo"]
    assert descriptor.input_schema["properties"]["message"]["type"] == "string"
    assert descriptor.output_schema["properties"]["echoed"]["type"] == "string"
    assert descriptor.requires_approval is True
    assert descriptor.timeout_seconds == 3


def test_duplicate_and_malformed_names_are_rejected() -> None:
    registry = ToolRegistry()
    registry.register(echo_spec())

    with pytest.raises(DuplicateToolError):
        registry.register(echo_spec())
    with pytest.raises(InvalidToolNameError):
        registry.register(echo_spec("Shell Exec; rm -rf /"))


def test_registration_is_impossible_once_trusted_startup_code_sealed_the_registry() -> None:
    registry = ToolRegistry()
    registry.register(echo_spec())
    registry.seal()

    with pytest.raises(RegistryLockedError):
        registry.register(echo_spec("test.other"))


async def test_valid_input_runs_the_tool_and_output_is_typed() -> None:
    rig = make_rig(echo_spec())

    result = await rig.runner.run(rig.request("test.echo", {"message": "hi"}))

    assert result == {"echoed": "hi"}


@pytest.mark.parametrize("arguments", [{}, {"message": 3}, {"message": "x", "extra": 1}])
async def test_invalid_input_is_rejected_before_the_handler_runs(
    arguments: dict[str, object],
) -> None:
    called: list[BaseModel] = []

    async def handler(ctx: object, data: BaseModel) -> BaseModel:
        called.append(data)
        return EchoOutput(echoed="x")

    rig = make_rig(
        ToolSpec(
            name="test.strict",
            description="d",
            input_model=EchoInput,
            output_model=EchoOutput,
            handler=handler,
        )
    )

    with pytest.raises(ToolInputError):
        await rig.runner.run(rig.request("test.strict", arguments))

    assert called == []


async def test_output_that_violates_the_output_schema_is_rejected() -> None:
    async def handler(ctx: object, data: BaseModel) -> BaseModel:
        return EchoInput(message="wrong model")

    rig = make_rig(
        ToolSpec(
            name="test.bad_output",
            description="d",
            input_model=EchoInput,
            output_model=EchoOutput,
            handler=handler,
        )
    )

    with pytest.raises(ToolOutputError):
        await rig.runner.run(rig.request("test.bad_output", {"message": "x"}))


async def test_an_unknown_tool_is_rejected() -> None:
    rig = make_rig(echo_spec())

    with pytest.raises(UnknownToolError):
        await rig.runner.run(rig.request("shell.exec", {"command": "ls"}))


async def test_a_mocked_tool_returns_canned_output_and_records_calls() -> None:
    mocked = mock_tool("test.mock", EchoInput, EchoOutput, result=EchoOutput(echoed="canned"))
    rig = make_rig(mocked.spec, granted={ORG_A: {"test.mock"}})

    result = await rig.runner.run(rig.request("test.mock", {"message": "ping"}))

    assert result == {"echoed": "canned"}
    assert [call.model_dump() for call in mocked.calls] == [{"message": "ping"}]
