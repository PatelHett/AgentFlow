"""ADR-027 through the real Temporal workflow (time-skipping) and the in-memory store: the attempts
of an Evaluator loop are visible per Step, and a worker retry resumes instead of repeating them.
"""

import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import pytest
from execution_support import ORG, Harness, InMemoryExecutionStore, linear, node, running_worker
from temporalio.client import WorkflowFailureError
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment

from agentflow_execution import ExecutionStatus
from agentflow_llm import LLMTransientError, MockProvider
from agentflow_tools import InMemoryAuditSink, InMemoryToolPermissions, ToolRegistry, ToolRunner
from worker.agent_versions import InMemoryAgentVersionLoader
from worker.registry import default_registry
from worker.store import StepStatus

pytestmark = pytest.mark.anyio

SETTINGS: dict[str, Any] = {
    "system_prompt": "You write.",
    "provider": "openai",
    "model": "gpt-4o-mini",
    "allowed_tools": [],
    "limits": {"max_tool_calls": 1, "max_retries": 1, "timeout_seconds": 30},
}


def final(**output: Any) -> str:  # noqa: ANN401
    return json.dumps({"action": "final", "output": output})


def verdict(v: str, reasons: list[str] | None = None) -> str:
    return final(verdict=v, reasons=reasons or [], suggested_fixes=[])


@dataclass
class Rig:
    harness: Harness
    llm: MockProvider
    writer: uuid.UUID
    judge: uuid.UUID

    def workflow(self, **evaluator: Any) -> dict[str, Any]:  # noqa: ANN401
        agent = node(
            "write",
            "agent.run",
            {
                "agent_version_id": str(self.writer),
                "evaluator": {
                    "agent_version_id": str(self.judge),
                    "rubric": "Be polite.",
                    **evaluator,
                },
            },
            max_attempts=2,
            retry_backoff_seconds=1,
        )
        return linear(agent)


@pytest.fixture
async def rig() -> AsyncIterator[Rig]:
    llm = MockProvider()
    versions = InMemoryAgentVersionLoader()
    writer = versions.add(ORG, {"name": "writer", **SETTINGS})
    judge = versions.add(
        ORG, {"name": "judge", **SETTINGS, "limits": {**SETTINGS["limits"], "delegation_depth": 0}}
    )
    registry = ToolRegistry()
    registry.seal()
    runner = ToolRunner(registry, InMemoryToolPermissions({ORG: set()}), InMemoryAuditSink())
    async with (
        await WorkflowEnvironment.start_time_skipping(
            data_converter=pydantic_data_converter
        ) as env,
        running_worker(
            env.client,
            InMemoryExecutionStore(),
            default_registry(lambda: llm, tools=runner, agent_versions=versions),
            tools=runner,
        ) as harness,
    ):
        yield Rig(harness, llm, writer, judge)


async def test_the_attempts_of_one_step_are_visible_in_its_row(rig: Rig) -> None:
    rig.llm.enqueue(final(answer="rude"))
    rig.llm.enqueue(verdict("fail", ["rude"]))
    rig.llm.enqueue(final(answer="polite"))
    rig.llm.enqueue(verdict("pass"))

    request, result = await rig.harness.run(rig.workflow())

    assert result.status == ExecutionStatus.COMPLETED
    row = rig.harness.store.steps[(request.execution_id, "write", 1)]  # one Step, one row
    assert row.status is StepStatus.COMPLETED
    assert row.details is not None
    attempts = row.details["evaluation"]["attempts"]
    assert [(a["attempt"], a["phase"]) for a in attempts] == [
        (1, "generation"),
        (1, "evaluation"),
        (2, "generation"),
        (2, "evaluation"),
    ]
    assert row.output is not None and row.output["evaluation"]["verified"] is True


async def test_a_failed_step_keeps_the_usage_of_every_attempt_and_the_typed_error(
    rig: Rig,
) -> None:
    for _ in range(2):
        rig.llm.enqueue(final(answer="rude"), prompt_tokens=10, completion_tokens=5)
        rig.llm.enqueue(verdict("fail", ["rude"]), prompt_tokens=7, completion_tokens=3)

    request = rig.harness.request(rig.workflow())
    handle = await rig.harness.start(request)
    with pytest.raises(WorkflowFailureError):
        await handle.result()

    assert rig.harness.store.statuses[request.execution_id] == ExecutionStatus.FAILED
    row = rig.harness.store.steps[(request.execution_id, "write", 1)]
    assert row.status is StepStatus.FAILED
    assert row.error is not None and "rubric" in row.error["message"]
    assert row.details is not None
    assert (row.details["prompt_tokens"], row.details["completion_tokens"]) == (34, 16)
    assert row.details["error_code"] == "EvaluationFailed"
    assert rig.harness.store.attempts(request.execution_id, "write") == 1  # not retried


async def test_a_worker_retry_does_not_run_the_recorded_attempts_again(rig: Rig) -> None:
    rig.llm.enqueue(final(answer="rude"))
    rig.llm.enqueue(verdict("fail", ["rude"]))
    rig.llm.enqueue_error(LLMTransientError("down"))  # attempt 2 of the loop fails (retryable)
    rig.llm.enqueue_error(LLMTransientError("down"))
    rig.llm.enqueue(final(answer="polite"))  # Temporal's retry resumes at the second generation
    rig.llm.enqueue(verdict("pass"))

    request, result = await rig.harness.run(rig.workflow())

    assert result.status == ExecutionStatus.COMPLETED
    assert len(rig.llm.requests) == 6  # the first generation and evaluation were not repeated
    steps = rig.harness.store.steps
    first, second = (
        steps[(request.execution_id, "write", 1)],
        steps[(request.execution_id, "write", 2)],
    )
    assert (first.status, second.status) == (StepStatus.FAILED, StepStatus.COMPLETED)
    assert first.details is not None and second.details is not None
    assert [a["phase"] for a in first.details["evaluation"]["attempts"]] == [
        "generation",
        "evaluation",
        "generation",  # the failed second attempt stays in the failed row's history
    ]
    carried = [a for a in second.details["evaluation"]["attempts"] if a.get("carried")]
    assert len(carried) == 2


async def test_for_each_iterations_keep_their_attempts_apart(rig: Rig) -> None:
    """ADR-024 x ADR-027: every iteration reuses the node id ``write``; the checkpoint of an
    iteration is read and written under its own Step key (``loop[i]/write``), so a retry resumes
    its own attempts and a later iteration never picks up an earlier one's."""
    body = node(
        "write",
        "agent.run",
        {
            "agent_version_id": str(rig.writer),
            "evaluator": {"agent_version_id": str(rig.judge), "rubric": "Be polite."},
        },
        max_attempts=2,
        retry_backoff_seconds=1,
    )
    loop = node(
        "loop",
        "control.for_each",
        {"items": "{{ payload.items }}", "concurrency": 1, "body": {"nodes": [body], "edges": []}},
    )
    rig.llm.enqueue(final(answer="rude"))  # item 0, attempt 1
    rig.llm.enqueue(verdict("fail", ["rude"]))
    rig.llm.enqueue_error(LLMTransientError("down"))  # item 0, attempt 2: fails, Temporal retries
    rig.llm.enqueue_error(LLMTransientError("down"))
    rig.llm.enqueue(final(answer="polite"))  # item 0 resumes at its second generation
    rig.llm.enqueue(verdict("pass"))
    rig.llm.enqueue(final(answer="other"))  # item 1 starts from nothing
    rig.llm.enqueue(verdict("pass"))

    request, result = await rig.harness.run(linear(loop), trigger_input={"items": ["x", "y"]})

    assert result.status == ExecutionStatus.COMPLETED
    assert len(rig.llm.requests) == 8  # item 0's recorded attempts were not repeated
    steps = rig.harness.store.steps
    resumed = steps[(request.execution_id, "loop[0]/write", 2)]
    assert resumed.details is not None
    assert len([a for a in resumed.details["evaluation"]["attempts"] if a.get("carried")]) == 2
    second = steps[(request.execution_id, "loop[1]/write", 1)]
    assert second.status is StepStatus.COMPLETED
    assert second.details is not None
    attempts = second.details["evaluation"]["attempts"]
    assert [(a["attempt"], a["phase"]) for a in attempts] == [(1, "generation"), (1, "evaluation")]
    assert not any(a.get("carried") for a in attempts)
    assert second.output is not None and second.output["answer"] == "other"
