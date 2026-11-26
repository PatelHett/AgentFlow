from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ValidationError

from agentflow_agents.errors import AgentInputError, describe_problems
from agentflow_agents.models import AgentRunResult, AgentUsage


class MockAgent[I: BaseModel, O: BaseModel]:
    """Test double with the same ``run`` contract as ``Agent``: no model, no tools."""

    def __init__(
        self, *, input_schema: type[I], output: O, usage: AgentUsage | None = None
    ) -> None:
        self._input_schema = input_schema
        self._output = output
        self._usage = usage or AgentUsage()
        self.inputs: list[I] = []
        self.trace_ids: list[str | None] = []

    async def run(
        self, raw_input: dict[str, Any], *, trace_id: str | None = None
    ) -> AgentRunResult[O]:
        self.trace_ids.append(trace_id)
        try:
            self.inputs.append(self._input_schema.model_validate(raw_input))
        except ValidationError as exc:
            raise AgentInputError(f"Invalid agent input: {describe_problems(exc)}") from exc
        return AgentRunResult(output=self._output, iterations=0, usage=self._usage)
