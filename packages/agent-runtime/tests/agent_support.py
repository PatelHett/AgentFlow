"""Shared test helpers (not a conftest, to keep mypy module names unique)."""

from collections.abc import Sequence
from decimal import Decimal

from pydantic import BaseModel

from agentflow_agents import Agent, AgentConfig, FakeToolGateway
from agentflow_llm import LLMRequest, LLMResponse, MockProvider
from agentflow_llm.untrusted import Source


class CostedProvider(MockProvider):
    """MockProvider that reports a fixed estimated cost per call (None: price unknown)."""

    def __init__(self, cost_per_call: Decimal | None) -> None:
        super().__init__()
        self._cost = cost_per_call

    async def complete(self, request: LLMRequest) -> LLMResponse:
        response = await super().complete(request)
        usage = response.usage.model_copy(update={"estimated_cost_usd": self._cost})
        return response.model_copy(update={"usage": usage})


FINAL_OK = '{"action": "final", "output": {"summary": "done", "score": 3}}'


class SummaryInput(BaseModel):
    text: str


class SummaryOutput(BaseModel):
    summary: str
    score: int


def tool_call(name: str, arguments: str = "{}") -> str:
    return f'{{"action": "tool", "tool": "{name}", "arguments": {arguments}}}'


def make_agent(
    provider: MockProvider,
    *,
    gateway: FakeToolGateway | None = None,
    allowed_tools: Sequence[str] = (),
    max_iterations: int = 5,
    timeout_seconds: float = 5.0,
    tool_timeout_seconds: float = 1.0,
    max_tool_calls: int | None = None,
    max_retries: int = 0,
    input_source: Source = "tool_output",
) -> Agent[SummaryInput, SummaryOutput]:
    config = AgentConfig(
        name="summarizer",
        system_prompt="You are a careful summarizer.",
        task_prompt="Summarize the text.",
        allowed_tools=list(allowed_tools),
        max_iterations=max_iterations,
        timeout_seconds=timeout_seconds,
        tool_timeout_seconds=tool_timeout_seconds,
        max_tool_calls=max_tool_calls,
        max_retries=max_retries,
        input_source=input_source,
    )
    return Agent(
        config=config,
        provider=provider,
        gateway=gateway or FakeToolGateway(),
        input_schema=SummaryInput,
        output_schema=SummaryOutput,
    )
