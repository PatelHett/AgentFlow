"""ADR-028: a webhook run hands the body to ``trigger.webhook`` as its ``payload`` output."""

from collections.abc import AsyncIterator

import pytest
from execution_support import Harness, InMemoryExecutionStore, edge, graph, node, running_worker
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment

from agentflow_execution import ExecutionStatus
from agentflow_llm import MockProvider
from worker.registry import default_registry

pytestmark = pytest.mark.anyio


@pytest.fixture
async def harness() -> AsyncIterator[Harness]:
    provider = MockProvider()
    store = InMemoryExecutionStore()
    async with (
        await WorkflowEnvironment.start_time_skipping(
            data_converter=pydantic_data_converter
        ) as env,
        running_worker(env.client, store, default_registry(lambda: provider)) as h,
    ):
        yield h


async def test_the_webhook_trigger_outputs_the_body_as_untrusted_payload(
    harness: Harness,
) -> None:
    body = {"order_id": "A-1001", "total": 42}
    definition = graph(
        [
            node("manual", "trigger.manual"),
            node("hook", "trigger.webhook"),
            node("pick", "action.transform", {"expression": "payload.order_id"}),
        ],
        [edge("hook", "pick")],
    )
    request = harness.request(definition, trigger_input=body).model_copy(
        update={"trigger_type": "webhook"}
    )

    result = await (await harness.start(request)).result()

    assert result.status == ExecutionStatus.COMPLETED
    hook_output = harness.store.steps[(request.execution_id, "hook", 1)].output
    assert hook_output == {
        "payload": body,
        "content_trust": "untrusted",
        "content_source": "webhook",
    }
    assert result.output == {"pick": {"value": "A-1001"}}
    assert harness.store.steps[(request.execution_id, "manual", 1)].output is None
