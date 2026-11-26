"""The worker logs structured lines for each node with the execution's trace id (ADR-018)."""

import io
import json
import logging
from collections.abc import AsyncIterator

import pytest
from execution_support import Harness, InMemoryExecutionStore, linear, node, running_worker
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment

from agentflow_execution.json_logging import configure_logging
from agentflow_llm import MockProvider
from worker.registry import default_registry

pytestmark = pytest.mark.anyio

TRACE = "feedfacefeedfacefeedfacefeedface"


@pytest.fixture
async def harness() -> AsyncIterator[Harness]:
    store = InMemoryExecutionStore()
    provider = MockProvider()
    async with (
        await WorkflowEnvironment.start_time_skipping(
            data_converter=pydantic_data_converter
        ) as env,
        running_worker(env.client, store, default_registry(lambda: provider)) as h,
    ):
        yield h


@pytest.fixture
def stream() -> io.StringIO:
    out = io.StringIO()
    configure_logging(service="agentflow-worker", stream=out)
    return out


def lines(stream: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(raw) for raw in stream.getvalue().splitlines()]


async def test_node_execution_is_logged_with_the_trace_id_and_no_payload(
    harness: Harness, stream: io.StringIO
) -> None:
    definition = linear(node("t", "action.transform", {"expression": "input.secret"}))
    request = harness.request(definition, trigger_input={"secret": "TOP-SECRET-PAYLOAD"})
    request = request.model_copy(update={"trace_id": TRACE})

    handle = await harness.start(request)
    await handle.result()
    logging.getLogger().handlers.clear()

    node_lines = [line for line in lines(stream) if line["logger"] == "agentflow.worker.node"]
    assert [line["message"] for line in node_lines] == [
        "node started",
        "node completed",
        "node started",
        "node completed",
    ]
    assert {line["trace_id"] for line in node_lines} == {TRACE}
    assert {line["node_id"] for line in node_lines} == {"start", "t"}
    assert all(line["service"] == "agentflow-worker" for line in node_lines)
    assert "TOP-SECRET-PAYLOAD" not in stream.getvalue()
