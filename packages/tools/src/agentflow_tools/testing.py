"""Mock tools for tests: canned output, recorded calls, no side effects."""

from dataclasses import dataclass, field

from pydantic import BaseModel

from agentflow_tools.spec import ToolContext, ToolSpec


@dataclass
class MockTool:
    spec: ToolSpec
    calls: list[BaseModel] = field(default_factory=list)


def mock_tool[I: BaseModel, O: BaseModel](
    name: str,
    input_model: type[I],
    output_model: type[O],
    *,
    result: O,
    description: str = "Mocked tool",
    **spec_options: object,
) -> MockTool:
    calls: list[BaseModel] = []

    async def handler(context: ToolContext, data: BaseModel) -> BaseModel:
        calls.append(data)
        return result

    spec = ToolSpec(
        name=name,
        description=description,
        input_model=input_model,
        output_model=output_model,
        handler=handler,
        **spec_options,  # type: ignore[arg-type]
    )
    return MockTool(spec, calls)
