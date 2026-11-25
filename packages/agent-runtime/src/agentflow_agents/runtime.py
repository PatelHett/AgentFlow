from __future__ import annotations

import asyncio
import json
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ValidationError

from agentflow_agents.errors import (
    AgentError,
    AgentInputError,
    AgentInvalidOutputError,
    AgentMaxIterationsError,
    AgentProviderError,
    AgentTimeoutError,
    AgentToolError,
    AgentToolPermissionError,
    AgentToolTimeoutError,
    describe_problems,
)
from agentflow_agents.gateway import ToolGateway
from agentflow_agents.models import (
    AgentConfig,
    AgentRunResult,
    AgentRunState,
    AgentStep,
    AgentUsage,
    ToolAuditRecord,
    ToolCall,
    ToolOutcome,
)
from agentflow_llm import LLMError, LLMProvider, LLMRequest, LLMStructuredOutputError, Message


class _GraphState(TypedDict):
    messages: list[Message]
    step: AgentStep | None
    output: dict[str, Any] | None


class _Run:
    """Mutable bookkeeping of one run; snapshots into a serializable AgentRunState."""

    def __init__(self, agent: str) -> None:
        self.agent = agent
        self.iterations = 0
        self.usage = AgentUsage()
        self.tool_calls: list[ToolAuditRecord] = []

    def snapshot(self, error: Exception | None = None) -> AgentRunState:
        return AgentRunState(
            agent=self.agent,
            status="failed" if error else "succeeded",
            iterations=self.iterations,
            usage=self.usage,
            tool_calls=list(self.tool_calls),
            error_type=type(error).__name__ if error else None,
            error_message=str(error) if error else None,
        )


def _failed[E: AgentError](run: _Run, error: E) -> E:
    error.state = run.snapshot(error)
    return error


class Agent[I: BaseModel, O: BaseModel]:
    """One bounded agent step. LangGraph drives the reasoning; tools go through a gateway."""

    def __init__(
        self,
        *,
        config: AgentConfig,
        provider: LLMProvider,
        gateway: ToolGateway,
        input_schema: type[I],
        output_schema: type[O],
    ) -> None:
        self._config = config
        self._provider = provider
        self._gateway = gateway
        self._input_schema = input_schema
        self._output_schema = output_schema

    def _initial_messages(self, agent_input: I) -> list[Message]:
        system = (
            f"{self._config.system_prompt}\n\n"
            "Reply with JSON only: either "
            '{"action": "final", "output": <object>} or '
            '{"action": "tool", "tool": <name>, "arguments": <object>}.\n'
            f"Allowed tools: {', '.join(self._config.allowed_tools) or 'none'}.\n"
            f"Final output JSON schema: {json.dumps(self._output_schema.model_json_schema())}"
        )
        user = f"{self._config.task_prompt}\n\nInput:\n{agent_input.model_dump_json()}"
        return [Message(role="system", content=system), Message(role="user", content=user)]

    async def run(
        self, raw_input: dict[str, Any], *, trace_id: str | None = None
    ) -> AgentRunResult[O]:
        """Run the agent. With a ``trace_id`` each LLM call gets the correlation id
        ``<trace_id>:<call number>``, so provider logs can be joined to the execution."""
        try:
            agent_input = self._input_schema.model_validate(raw_input)
        except ValidationError as exc:
            raise AgentInputError(f"Invalid agent input: {describe_problems(exc)}") from exc

        run = _Run(self._config.name)

        async def reason(state: _GraphState) -> _GraphState:
            try:
                response = await self._provider.complete_structured(
                    LLMRequest(
                        messages=state["messages"],
                        model=self._config.model,
                        correlation_id=f"{trace_id}:{run.iterations + 1}" if trace_id else None,
                    ),
                    AgentStep,
                )
            except LLMStructuredOutputError as exc:
                run.iterations += 1
                raise _failed(
                    run, AgentInvalidOutputError("Model reply is not a valid agent step")
                ) from exc
            except LLMError as exc:
                raise _failed(
                    run, AgentProviderError(f"LLM provider failed: {type(exc).__name__}")
                ) from exc
            run.iterations += 1
            run.usage = run.usage.plus(response.response.usage, response.response.correlation_id)
            step = response.data
            if step.action == "tool" and run.iterations >= self._config.max_iterations:
                raise _failed(
                    run,
                    AgentMaxIterationsError(
                        f"No final output within {self._config.max_iterations} iterations"
                    ),
                )
            messages = [
                *state["messages"],
                Message(role="assistant", content=response.response.content),
            ]
            return {"messages": messages, "step": step, "output": step.output}

        async def act(state: _GraphState) -> _GraphState:
            step = state["step"]
            if step is None or step.tool is None:  # unreachable: route only sends tool steps here
                raise _failed(run, AgentInvalidOutputError("Tool step without a tool"))
            result = await self._call_tool(run, ToolCall(tool=step.tool, arguments=step.arguments))
            note = f"Tool {step.tool} result: {json.dumps(result)}"
            messages = [*state["messages"], Message(role="user", content=note)]
            return {"messages": messages, "step": None, "output": None}

        def route(state: _GraphState) -> Literal["act", "done"]:
            step = state["step"]
            return "act" if step is not None and step.action == "tool" else "done"

        graph: StateGraph[_GraphState, None, _GraphState, _GraphState] = StateGraph(_GraphState)
        graph.add_node("reason", reason)
        graph.add_node("act", act)
        graph.add_edge(START, "reason")
        graph.add_conditional_edges("reason", route, {"act": "act", "done": END})
        graph.add_edge("act", "reason")
        initial: _GraphState = {
            "messages": self._initial_messages(agent_input),
            "step": None,
            "output": None,
        }
        try:
            async with asyncio.timeout(self._config.timeout_seconds):
                final = await graph.compile().ainvoke(initial)
        except TimeoutError as exc:
            raise _failed(
                run, AgentTimeoutError(f"Run exceeded {self._config.timeout_seconds}s")
            ) from exc
        try:
            output = self._output_schema.model_validate(final["output"])
        except ValidationError as exc:
            raise _failed(
                run, AgentInvalidOutputError(f"Invalid output: {describe_problems(exc)}")
            ) from exc
        return AgentRunResult(
            output=output,
            iterations=run.iterations,
            usage=run.usage,
            tool_calls=list(run.tool_calls),
        )

    async def _record(
        self, run: _Run, call: ToolCall, outcome: ToolOutcome, reason: str | None
    ) -> None:
        record = ToolAuditRecord(agent=run.agent, call=call, outcome=outcome, reason=reason)
        run.tool_calls.append(record)
        await self._gateway.audit(run.agent, record)

    async def _call_tool(self, run: _Run, call: ToolCall) -> dict[str, Any]:
        denial: str | None = None
        if call.tool not in self._config.allowed_tools:
            denial = "tool is not in the agent's allowed tools"
        else:
            decision = await self._gateway.authorize(run.agent, call)
            if not decision.allowed:
                denial = decision.reason or "denied by the tool gateway"
        if denial is not None:
            await self._record(run, call, "denied", denial)
            raise _failed(
                run,
                AgentToolPermissionError(f"Tool {call.tool!r} denied: {denial}", tool=call.tool),
            )
        try:
            async with asyncio.timeout(self._config.tool_timeout_seconds):
                result = await self._gateway.invoke(run.agent, call)
        except TimeoutError as exc:
            await self._record(run, call, "timed_out", None)
            raise _failed(
                run, AgentToolTimeoutError(f"Tool {call.tool!r} timed out", tool=call.tool)
            ) from exc
        except Exception as exc:
            await self._record(run, call, "failed", type(exc).__name__)
            raise _failed(
                run, AgentToolError(f"Tool {call.tool!r} failed", tool=call.tool)
            ) from exc
        await self._record(run, call, "succeeded", None)
        return result
