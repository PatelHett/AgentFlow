"""Activity of the scheduled-run workflow (ADR-015): decide and record one scheduled fire.

The decision (on time, missed, superseded, outside the catch-up window) is made here, not in
workflow code, so the workflow stays a thin deterministic shell and the cron arithmetic never
runs inside the Temporal sandbox. The inputs (``scheduled_for`` and ``now``) come from the
workflow, so a retried activity decides the same way.
"""

import asyncio
from typing import Any

from temporalio import activity
from temporalio.exceptions import ApplicationError

from agentflow_execution import ErrorType, ExecutionStatus, decide_fire, new_trace_id
from worker.errors import ScheduleTargetError
from worker.messages import RecordedRun, RecordScheduledInput
from worker.store import ScheduleStore

RECORD_SCHEDULED = "record_scheduled_execution"


class ScheduledActivities:
    def __init__(self, store: ScheduleStore) -> None:
        self._store = store

    def all(self) -> list[Any]:
        return [self.record_scheduled_execution]

    @activity.defn(name=RECORD_SCHEDULED)
    async def record_scheduled_execution(self, data: RecordScheduledInput) -> RecordedRun:
        decision = decide_fire(data.request, data.scheduled_for, data.now)
        dropped = (
            None
            if decision.run
            else {"type": ErrorType.MISSED_SCHEDULE.value, "message": decision.reason}
        )
        try:
            recorded = await asyncio.to_thread(
                self._store.record_scheduled_execution,
                data.request,
                data.execution_id,
                data.scheduled_for,
                data.now,
                dropped,
                new_trace_id(),  # in the activity: workflow code must stay deterministic
            )
        except ScheduleTargetError as exc:
            raise ApplicationError(
                str(exc), type=ErrorType.WORKFLOW_INVALID.value, non_retryable=True
            ) from exc
        return RecordedRun(
            execution_id=recorded.execution_id,
            workflow_version_id=recorded.workflow_version_id,
            status=recorded.status,
            run=recorded.status is ExecutionStatus.PENDING,
            trace_id=recorded.trace_id,
        )
