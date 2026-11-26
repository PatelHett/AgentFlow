"""Wiring: build a Temporal worker for the execution and scheduled-run workflows."""

from temporalio.client import Client
from temporalio.worker import Worker

from agentflow_tools import ToolRunner
from worker.activities.execution import DEFAULT_APPROVAL_TTL_SECONDS, ExecutionActivities
from worker.activities.scheduled import ScheduledActivities
from worker.registry import NodeRegistry
from worker.store import WorkerStore
from worker.workflows.execution import ExecutionWorkflow
from worker.workflows.scheduled import ScheduledRunWorkflow


def build_worker(
    client: Client,
    task_queue: str,
    store: WorkerStore,
    registry: NodeRegistry,
    tools: ToolRunner | None = None,
    approval_ttl_seconds: int = DEFAULT_APPROVAL_TTL_SECONDS,
) -> Worker:
    return Worker(
        client,
        task_queue=task_queue,
        workflows=[ExecutionWorkflow, ScheduledRunWorkflow],
        activities=[
            *ExecutionActivities(store, registry, tools, approval_ttl_seconds).all(),
            *ScheduledActivities(store).all(),
        ],
    )
