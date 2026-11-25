"""Wiring: build a Temporal worker for the execution workflow and its activities."""

from temporalio.client import Client
from temporalio.worker import Worker

from agentflow_tools import ToolRunner
from worker.activities.execution import ExecutionActivities
from worker.registry import NodeRegistry
from worker.store import ExecutionStore
from worker.workflows.execution import ExecutionWorkflow


def build_worker(
    client: Client,
    task_queue: str,
    store: ExecutionStore,
    registry: NodeRegistry,
    tools: ToolRunner | None = None,
) -> Worker:
    return Worker(
        client,
        task_queue=task_queue,
        workflows=[ExecutionWorkflow],
        activities=ExecutionActivities(store, registry, tools).all(),
    )
