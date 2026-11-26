"""ADR-027: the Evaluator and bounded retries inside one ``agent.run`` Step.

The handler is driven directly (the Temporal workflow around it is unchanged by this ADR; the
history tests below drive ``execute_node`` through the in-memory store). In-memory ports, mock
tools, scripted mock LLM: every reply is queued in call order (Agent, Evaluator, Agent, ...).
"""

import asyncio
import json
import uuid
from dataclasses import dataclass, field
from typing import Any

import pytest
from execution_support import ORG
from pydantic import BaseModel

from agentflow_execution import ErrorType
from agentflow_llm import LLMTransientError, MockProvider
from agentflow_tools import InMemoryAuditSink, InMemoryToolPermissions, ToolRegistry, ToolRunner
from agentflow_tools.testing import MockTool, mock_tool
from worker.agent_versions import InMemoryAgentVersionLoader
from worker.errors import NodeExecutionError
from worker.plan import PlanNode
from worker.registry import NodeContext, NodeRegistry, NodeResult, default_registry

pytestmark = pytest.mark.anyio

EXECUTION = uuid.UUID("00000000-0000-0000-0000-0000000000e2")


class SendIn(BaseModel):
    to: str


class SendOut(BaseModel):
    sent: bool


class LookupIn(BaseModel):
    q: str


class LookupOut(BaseModel):
    found: str


def final(**output: Any) -> str:  # noqa: ANN401
    return json.dumps({"action": "final", "output": output})


def verdict(v: str, reasons: list[str] | None = None, fixes: list[str] | None = None) -> str:
    return final(verdict=v, reasons=reasons or [], suggested_fixes=fixes or [])


def call(tool: str, **arguments: Any) -> str:  # noqa: ANN401
    return json.dumps({"action": "tool", "tool": tool, "arguments": arguments})


class MemoryCheckpoints:
    """Stands in for the store-backed step checkpoint: the attempts recorded so far."""

    def __init__(self) -> None:
        self.saved: list[dict[str, Any]] = []
        self.on_save: Any = None

    async def load(self) -> list[dict[str, Any]]:
        return list(self.saved[-1]["attempts"]) if self.saved else []

    async def save(self, evaluation: dict[str, Any]) -> None:
        self.saved.append(json.loads(json.dumps(evaluation)))
        if self.on_save is not None:
            self.on_save(evaluation)


@dataclass
class Rig:
    registry: NodeRegistry
    llm: MockProvider
    lookup: MockTool
    send: MockTool
    versions: InMemoryAgentVersionLoader
    audit: InMemoryAuditSink
    checkpoints: MemoryCheckpoints = field(default_factory=MemoryCheckpoints)

    def agent(self, **changes: Any) -> uuid.UUID:  # noqa: ANN401
        return self.versions.add(ORG, self._settings("writer", **changes))

    def judge(self, **changes: Any) -> uuid.UUID:  # noqa: ANN401
        return self.versions.add(ORG, self._settings("judge", **changes))

    @staticmethod
    def _settings(name: str, **changes: Any) -> dict[str, Any]:  # noqa: ANN401
        return {
            "name": name,
            "system_prompt": f"You are the {name}.",
            "provider": "openai",
            "model": "gpt-4o-mini",
            "temperature": 0.0,
            "allowed_tools": [],
            "limits": {"max_tool_calls": 3, "max_retries": 1, "timeout_seconds": 30},
            "execution_mode": "approval",
            **changes,
        }

    async def run(
        self,
        agent: uuid.UUID,
        judge: uuid.UUID,
        *,
        rubric: str = "The answer must be polite.",
        checkpoints: MemoryCheckpoints | None = None,
        **evaluator: Any,  # noqa: ANN401
    ) -> NodeResult:
        config = {
            "agent_version_id": str(agent),
            "evaluator": {"agent_version_id": str(judge), "rubric": rubric, **evaluator},
        }
        ctx = NodeContext(
            organization_id=ORG,
            execution_id=EXECUTION,
            node=PlanNode(id="writer", type="agent.run", config=config),
            trigger_input={"q": "hi"},
            upstream={},
            attempt=1,
            checkpoints=self.checkpoints if checkpoints is None else checkpoints,
        )
        return await self.registry.handler("agent.run")(ctx)

    async def failure(
        self, agent: uuid.UUID, judge: uuid.UUID, **kwargs: Any  # noqa: ANN401
    ) -> NodeExecutionError:
        with pytest.raises(NodeExecutionError) as info:
            await self.run(agent, judge, **kwargs)
        return info.value


@pytest.fixture
def rig() -> Rig:
    lookup = mock_tool("data.lookup", LookupIn, LookupOut, result=LookupOut(found="x"))
    send = mock_tool(
        "mail.send", SendIn, SendOut, result=SendOut(sent=True), requires_approval=True
    )
    registry = ToolRegistry()
    registry.register(lookup.spec)
    registry.register(send.spec)
    registry.seal()
    audit = InMemoryAuditSink()
    permissions = InMemoryToolPermissions({ORG: {"data.lookup", "mail.send"}})
    runner = ToolRunner(registry, permissions, audit)
    llm = MockProvider()
    versions = InMemoryAgentVersionLoader()
    node_registry = default_registry(lambda: llm, tools=runner, agent_versions=versions)
    return Rig(node_registry, llm, lookup, send, versions, audit)


def phases(result: NodeResult) -> list[tuple[int, str]]:
    assert result.details is not None
    return [(a["attempt"], a["phase"]) for a in result.details["evaluation"]["attempts"]]


async def test_first_output_fails_second_passes_two_agent_attempts_and_two_evaluator_calls(
    rig: Rig,
) -> None:
    rig.llm.enqueue(final(answer="give me that"))
    rig.llm.enqueue(verdict("fail", ["rude"], ["be polite"]))
    rig.llm.enqueue(final(answer="could you pass that, please"))
    rig.llm.enqueue(verdict("pass"))

    result = await rig.run(rig.agent(), rig.judge())

    assert result.output["answer"] == "could you pass that, please"
    assert result.output["evaluation"] == {"verdict": "pass", "attempts": 2, "verified": True}
    assert phases(result) == [
        (1, "generation"),
        (1, "evaluation"),
        (2, "generation"),
        (2, "evaluation"),
    ]
    assert result.details is not None
    assert result.details["evaluation"]["outcome"] == "passed"
    # the second attempt received the Evaluator's feedback, labelled as advice
    second_prompt = json.dumps([m.content for m in rig.llm.requests[2].messages])
    assert "be polite" in second_prompt and "evaluator_feedback" in second_prompt


async def test_exhaustion_with_fail_ends_the_step_failed_with_evaluation_failed_and_the_reasons(
    rig: Rig,
) -> None:
    for text in ("one", "two"):  # max_attempts defaults to 2: the first run counts
        rig.llm.enqueue(final(answer=text))
        rig.llm.enqueue(verdict("fail", [f"{text} is rude"], ["be polite"]))

    error = await rig.failure(rig.agent(), rig.judge())

    assert error.error_type is ErrorType.AGENT_FAILED
    assert error.details is not None
    assert error.details["error_code"] == "EvaluationFailed"
    assert "two is rude" in str(error) and "2 attempts" in str(error)
    assert error.details["evaluation"]["outcome"] == "exhausted_failed"
    assert [(a["attempt"], a["phase"]) for a in error.details["evaluation"]["attempts"]] == [
        (1, "generation"),
        (1, "evaluation"),
        (2, "generation"),
        (2, "evaluation"),
    ]
    assert len(rig.llm.requests) == 4  # never a third attempt


async def test_max_attempts_three_allows_three_agent_attempts(rig: Rig) -> None:
    for text, v in (("a", "fail"), ("b", "fail"), ("c", "pass")):
        rig.llm.enqueue(final(answer=text))
        rig.llm.enqueue(verdict(v))

    result = await rig.run(rig.agent(), rig.judge(), max_attempts=3)

    assert result.output["answer"] == "c"
    assert result.output["evaluation"]["attempts"] == 3


async def test_return_last_returns_the_last_output_flagged_unverified(rig: Rig) -> None:
    for text in ("one", "two"):
        rig.llm.enqueue(final(answer=text))
        rig.llm.enqueue(verdict("fail", ["still rude"]))

    result = await rig.run(rig.agent(), rig.judge(), on_exhausted="return_last")

    assert result.output["answer"] == "two"
    assert result.output["evaluation"] == {"verdict": "fail", "attempts": 2, "verified": False}
    assert result.details is not None
    assert result.details["evaluation"]["outcome"] == "exhausted_returned_unverified"
    assert result.details["evaluation"]["verified"] is False


async def test_the_evaluator_cannot_change_the_output_and_every_attempt_keeps_it_byte_identical(
    rig: Rig,
) -> None:
    first = {"answer": "give me that", "nested": {"n": [1, 2.5, "ü"]}}
    rig.llm.enqueue(final(**first))
    # an Evaluator that tries to smuggle in replacement content is refused, never applied
    rig.llm.enqueue(final(verdict="pass", reasons=[], suggested_fixes=[], replacement={"x": 1}))
    rig.llm.enqueue(verdict("pass"))  # the retry of the malformed answer

    result = await rig.run(rig.agent(), rig.judge())

    assert result.details is not None
    generation = result.details["evaluation"]["attempts"][0]
    assert json.dumps(generation["output"], sort_keys=True) == json.dumps(first, sort_keys=True)
    assert {k: v for k, v in result.output.items() if k != "evaluation"} == first
    assert "replacement" not in result.output


async def test_every_attempt_is_recorded_with_attempt_phase_tokens_and_agent_version(
    rig: Rig,
) -> None:
    agent, judge = rig.agent(), rig.judge()
    rig.llm.enqueue(final(answer="a"), prompt_tokens=10, completion_tokens=5)
    rig.llm.enqueue(verdict("fail", ["no"]), prompt_tokens=7, completion_tokens=3)
    rig.llm.enqueue(final(answer="b"), prompt_tokens=11, completion_tokens=6)
    rig.llm.enqueue(verdict("pass"), prompt_tokens=8, completion_tokens=2)

    result = await rig.run(agent, judge)

    assert result.details is not None
    attempts = result.details["evaluation"]["attempts"]
    summary = [
        (a["attempt"], a["phase"], a["agent_version_id"], a["prompt_tokens"], a["completion_tokens"])
        for a in attempts
    ]
    assert summary == [
        (1, "generation", str(agent), 10, 5),
        (1, "evaluation", str(judge), 7, 3),
        (2, "generation", str(agent), 11, 6),
        (2, "evaluation", str(judge), 8, 2),
    ]
    assert attempts[1]["reasons"] == ["no"] and attempts[1]["verdict"] == "fail"
    assert all("duration_ms" in a and a["model"] == "gpt-4o-mini" for a in attempts)
    # the Step's usage is the sum of every call, so the ADR-017 totals include all of them
    assert (result.details["prompt_tokens"], result.details["completion_tokens"]) == (36, 16)
    assert result.details["llm_calls"] == 4
