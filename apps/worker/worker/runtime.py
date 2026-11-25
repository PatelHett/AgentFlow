"""Wiring: build a Temporal worker for the execution and scheduled-run workflows."""

from temporalio.client import Client
from temporalio.worker import Worker

from worker.activities.execution import ExecutionActivities
from worker.activities.scheduled import ScheduledActivities
from worker.registry import NodeRegistry
from worker.store import WorkerStore
from worker.workflows.execution import ExecutionWorkflow
from worker.workflows.scheduled import ScheduledRunWorkflow


def build_worker(
    client: Client, task_queue: str, store: WorkerStore, registry: NodeRegistry
) -> Worker:
    return Worker(
        client,
        task_queue=task_queue,
        workflows=[ExecutionWorkflow, ScheduledRunWorkflow],
        activities=[*ExecutionActivities(store, registry).all(), *ScheduledActivities(store).all()],
    )
