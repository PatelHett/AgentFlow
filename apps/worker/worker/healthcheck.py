"""Container health check: is a worker actually polling the execution task queue?

``python -m worker.healthcheck`` exits 0 only when Temporal reports at least one poller on the
configured task queue, which proves the worker process is connected and serving, not merely
alive. (Replaces the ADR-002 placeholder that only inspected PID 1.)
"""

import asyncio
import sys

from temporalio.api.enums.v1 import TaskQueueType
from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.api.workflowservice.v1 import DescribeTaskQueueRequest
from temporalio.client import Client

from agentflow_execution import connect
from worker.config import WorkerSettings, load_worker_settings


async def worker_is_polling(client: Client, task_queue: str) -> bool:
    response = await client.workflow_service.describe_task_queue(
        DescribeTaskQueueRequest(
            namespace=client.namespace,
            task_queue=TaskQueue(name=task_queue),
            task_queue_type=TaskQueueType.TASK_QUEUE_TYPE_WORKFLOW,
        )
    )
    return len(response.pollers) > 0


async def check(settings: WorkerSettings) -> bool:
    client = await asyncio.wait_for(
        connect(settings.temporal_address, settings.temporal_namespace), timeout=5
    )
    return await asyncio.wait_for(worker_is_polling(client, settings.task_queue), timeout=5)


def main() -> None:
    try:
        healthy = asyncio.run(check(load_worker_settings()))
    except Exception:  # noqa: BLE001 - any failure means unhealthy
        healthy = False
    sys.exit(0 if healthy else 1)


if __name__ == "__main__":
    main()
