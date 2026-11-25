"""Temporal client helpers used by the API (and by tests). The client never runs workflow code."""

from dataclasses import dataclass
from datetime import timedelta

from temporalio.client import Client
from temporalio.common import WorkflowIDConflictPolicy, WorkflowIDReusePolicy
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.exceptions import WorkflowAlreadyStartedError

from agentflow_execution.contract import (
    SIGNAL_NAME,
    WORKFLOW_NAME,
    ExecutionRequest,
    SignalMessage,
    workflow_id_for,
)


@dataclass(frozen=True)
class StartOutcome:
    workflow_id: str
    run_id: str | None
    already_started: bool


async def connect(address: str, namespace: str = "default") -> Client:
    return await Client.connect(
        address, namespace=namespace, data_converter=pydantic_data_converter
    )


async def start_execution(
    client: Client,
    request: ExecutionRequest,
    *,
    task_queue: str,
    execution_timeout: timedelta | None = None,
) -> StartOutcome:
    """Start the workflow for an execution exactly once.

    The workflow id is derived from the execution id and ids are never reused (even after the
    workflow closed), so a duplicate start is refused by Temporal and reported as
    ``already_started`` instead of running the execution twice.
    """
    workflow_id = workflow_id_for(request.execution_id)
    try:
        handle = await client.start_workflow(
            WORKFLOW_NAME,
            request,
            id=workflow_id,
            task_queue=task_queue,
            execution_timeout=execution_timeout,
            id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
            id_conflict_policy=WorkflowIDConflictPolicy.FAIL,
        )
    except WorkflowAlreadyStartedError:
        return StartOutcome(workflow_id, None, already_started=True)
    return StartOutcome(workflow_id, handle.result_run_id, already_started=False)


async def cancel_execution(client: Client, execution_workflow_id: str) -> None:
    await client.get_workflow_handle(execution_workflow_id).cancel()


async def signal_execution(
    client: Client, execution_workflow_id: str, message: SignalMessage
) -> None:
    await client.get_workflow_handle(execution_workflow_id).signal(SIGNAL_NAME, message)
