"""Reconciliation of execution rows with Temporal (ADR-011).

Workflow code records the terminal state of an execution, but when Temporal ends a workflow
without running any of it (terminate, the execution-timeout backstop, retention loss) the row
stays open forever. ``reconcile_open_executions`` finds open rows whose workflow is closed or
missing and moves them to the matching terminal state with a recorded reason. It is idempotent
(``finish_execution`` only ever moves non-terminal rows) and safe to run concurrently.

Callable from the ``reconcile_executions`` activity, from the worker's periodic task
(``reconcile_forever``) or by hand.
"""

import asyncio
import datetime as dt
import logging
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Protocol

from temporalio.client import Client

from agentflow_execution import (
    ExecutionStatus,
    WorkflowOutcome,
    reconciled_terminal,
    workflow_outcome,
)
from worker.store import ExecutionStore, ReconcileStore, StepStatus

logger = logging.getLogger("agentflow.worker.reconcile")

DEFAULT_GRACE = timedelta(minutes=10)  # a fresh row may simply not have started yet
DEFAULT_INTERVAL_SECONDS = 300.0
BATCH_SIZE = 100


class ReconcilableStore(ExecutionStore, ReconcileStore, Protocol):
    """The part of the worker store reconciliation needs."""


@dataclass(frozen=True)
class Reconciled:
    execution_id: uuid.UUID
    status: ExecutionStatus
    outcome: WorkflowOutcome


async def reconcile_open_executions(
    store: ReconcilableStore,
    client: Client,
    *,
    grace: timedelta = DEFAULT_GRACE,
    now: dt.datetime | None = None,
) -> list[Reconciled]:
    """Close every open execution (older than ``grace``) whose workflow is no longer running."""
    cutoff = (now or dt.datetime.now(dt.UTC)) - grace
    done: list[Reconciled] = []
    after: uuid.UUID | None = None
    while True:
        batch = await asyncio.to_thread(store.list_open_executions, cutoff, after, BATCH_SIZE)
        for row in batch:
            outcome = await workflow_outcome(client, row.temporal_workflow_id)
            terminal = reconciled_terminal(outcome)
            if terminal is None:
                continue
            status, error = terminal
            step_status = (
                StepStatus.CANCELLED if status is ExecutionStatus.CANCELLED else StepStatus.FAILED
            )
            await asyncio.to_thread(
                store.close_open_steps,
                row.organization_id,
                row.execution_id,
                None,
                step_status,
                error,
            )
            result = await asyncio.to_thread(
                store.finish_execution, row.organization_id, row.execution_id, status, None, error
            )
            if result is status:
                logger.warning(
                    "reconciled execution %s: %s (%s)", row.execution_id, status, outcome
                )
                done.append(Reconciled(row.execution_id, status, outcome))
        if len(batch) < BATCH_SIZE:
            return done
        after = batch[-1].execution_id


async def reconcile_forever(
    store: ReconcilableStore,
    client: Client,
    *,
    interval_seconds: float = DEFAULT_INTERVAL_SECONDS,
    grace: timedelta = DEFAULT_GRACE,
) -> None:
    """The worker's small periodic task. Failures are logged and retried at the next tick."""
    while True:
        try:
            await reconcile_open_executions(store, client, grace=grace)
        except Exception:
            logger.exception("execution reconciliation failed")
        await asyncio.sleep(interval_seconds)
