"""Temporal Schedule helpers used by the API (and by tests). The client never runs workflow code.

One AgentFlow schedule is one Temporal Schedule whose id is derived from organization, workflow
and name, so scheduling the same thing twice is refused by Temporal itself.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from temporalio.client import (
    Client,
    Schedule,
    ScheduleActionStartWorkflow,
    ScheduleAlreadyRunningError,
    ScheduleBackfill,
    ScheduleDescription,
    ScheduleOverlapPolicy,
    SchedulePolicy,
    ScheduleSpec,
    ScheduleState,
    ScheduleUpdate,
    ScheduleUpdateInput,
)
from temporalio.service import RPCError, RPCStatusCode

from agentflow_execution.scheduling import (
    MIN_CATCHUP_WINDOW_SECONDS,
    SCHEDULED_WORKFLOW_NAME,
    MissedPolicy,
    ScheduleDefinition,
    ScheduledRunRequest,
)


class ScheduleExistsError(Exception):
    """A Temporal schedule with this id already exists."""


class ScheduleNotFoundError(Exception):
    """No Temporal schedule has this id."""


@dataclass(frozen=True)
class ScheduleInfo:
    paused: bool
    cron: str
    timezone: str
    workflow_type: str
    task_queue: str
    next_runs: list[datetime]
    action_count: int
    request: ScheduledRunRequest


def _catchup_window(definition: ScheduleDefinition) -> timedelta:
    # Temporal itself drops runs older than this when the *server* was unavailable. "skip" uses
    # the smallest window Temporal accepts; the other policies decide in the run workflow.
    if definition.missed_policy is MissedPolicy.SKIP:
        return timedelta(seconds=MIN_CATCHUP_WINDOW_SECONDS)
    return timedelta(seconds=definition.catchup_window_seconds)


def _build(definition: ScheduleDefinition, task_queue: str) -> Schedule:
    request: ScheduledRunRequest = definition.run_request()
    return Schedule(
        action=ScheduleActionStartWorkflow(
            SCHEDULED_WORKFLOW_NAME,
            request,
            # Temporal appends the scheduled time, so every fire gets its own workflow id.
            id=f"{definition.temporal_schedule_id}-run",
            task_queue=task_queue,
            execution_timeout=(
                timedelta(seconds=definition.timeout_seconds + 600)
                if definition.timeout_seconds
                else None
            ),
        ),
        spec=ScheduleSpec(cron_expressions=[definition.cron], time_zone_name=definition.timezone),
        policy=SchedulePolicy(
            overlap=ScheduleOverlapPolicy.SKIP,
            catchup_window=_catchup_window(definition),
            pause_on_failure=False,
        ),
        state=ScheduleState(paused=not definition.enabled),
    )


def _not_found(exc: RPCError) -> bool:
    return exc.status is RPCStatusCode.NOT_FOUND


async def create_schedule(
    client: Client, definition: ScheduleDefinition, *, task_queue: str
) -> None:
    try:
        await client.create_schedule(
            definition.temporal_schedule_id, _build(definition, task_queue)
        )
    except ScheduleAlreadyRunningError as exc:
        raise ScheduleExistsError(definition.temporal_schedule_id) from exc


async def update_schedule(
    client: Client, definition: ScheduleDefinition, *, task_queue: str | None = None
) -> None:
    """Replace the schedule's spec, action, policy and paused state with the definition's."""
    handle = client.get_schedule_handle(definition.temporal_schedule_id)

    async def replace(update: ScheduleUpdateInput) -> ScheduleUpdate:
        queue = task_queue
        if queue is None:
            action = update.description.schedule.action
            if not isinstance(action, ScheduleActionStartWorkflow):
                raise TypeError("schedule does not start a workflow")
            queue = action.task_queue
        return ScheduleUpdate(schedule=_build(definition, queue))

    try:
        await handle.update(replace)
    except RPCError as exc:
        if _not_found(exc):
            raise ScheduleNotFoundError(definition.temporal_schedule_id) from exc
        raise


async def set_schedule_paused(client: Client, temporal_schedule_id: str, *, paused: bool) -> None:
    handle = client.get_schedule_handle(temporal_schedule_id)
    try:
        if paused:
            await handle.pause(note="disabled in AgentFlow")
        else:
            await handle.unpause(note="enabled in AgentFlow")
    except RPCError as exc:
        if _not_found(exc):
            raise ScheduleNotFoundError(temporal_schedule_id) from exc
        raise


async def delete_schedule(client: Client, temporal_schedule_id: str) -> None:
    """Idempotent: deleting a schedule that is already gone is not an error."""
    try:
        await client.get_schedule_handle(temporal_schedule_id).delete()
    except RPCError as exc:
        if not _not_found(exc):
            raise


async def list_schedule_ids(client: Client, prefix: str) -> list[str]:
    """Ids of the Temporal schedules whose id starts with ``prefix`` (all of them are scanned)."""
    return sorted([s.id async for s in await client.list_schedules() if s.id.startswith(prefix)])


async def _info(client: Client, description: ScheduleDescription) -> ScheduleInfo:
    action = description.schedule.action
    if not isinstance(action, ScheduleActionStartWorkflow):
        raise TypeError("schedule does not start a workflow")
    # Temporal stores the cron as calendars; the schedule's own definition is in the action.
    [request] = await client.data_converter.decode(action.args, [ScheduledRunRequest])
    return ScheduleInfo(
        paused=description.schedule.state.paused,
        cron=request.cron,
        timezone=description.schedule.spec.time_zone_name or "UTC",
        request=request,
        workflow_type=action.workflow,
        task_queue=action.task_queue,
        next_runs=[t.astimezone(UTC) for t in description.info.next_action_times],
        action_count=description.info.num_actions,
    )


async def describe_schedule(client: Client, temporal_schedule_id: str) -> ScheduleInfo:
    try:
        return await _info(
            client, await client.get_schedule_handle(temporal_schedule_id).describe()
        )
    except RPCError as exc:
        if _not_found(exc):
            raise ScheduleNotFoundError(temporal_schedule_id) from exc
        raise


async def backfill_schedule(
    client: Client, temporal_schedule_id: str, *, start: datetime, end: datetime
) -> None:
    """Ask Temporal to run the occurrences between ``start`` and ``end`` as if they were due now.

    Used to reproduce downtime in tests and by operators to recover runs after an outage.
    """
    handle = client.get_schedule_handle(temporal_schedule_id)
    try:
        await handle.backfill(
            ScheduleBackfill(start_at=start, end_at=end, overlap=ScheduleOverlapPolicy.ALLOW_ALL)
        )
    except RPCError as exc:
        if _not_found(exc):
            raise ScheduleNotFoundError(temporal_schedule_id) from exc
        raise


async def trigger_schedule(client: Client, temporal_schedule_id: str) -> None:
    """Fire the schedule once now, as if its next occurrence were due."""
    try:
        await client.get_schedule_handle(temporal_schedule_id).trigger()
    except RPCError as exc:
        if _not_found(exc):
            raise ScheduleNotFoundError(temporal_schedule_id) from exc
        raise
