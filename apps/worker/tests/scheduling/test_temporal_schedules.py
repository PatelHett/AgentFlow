"""Seam 2: Temporal Schedules integration against the real (dev) Temporal server.

Every schedule is created under a random organization and workflow id on a unique task queue
that no worker polls, is paused or never due during the test, and is deleted afterwards.
"""

import datetime as dt
import uuid
from collections.abc import AsyncIterator

import pytest
from temporalio.client import Client

from agentflow_execution import (
    SCHEDULED_WORKFLOW_NAME,
    MissedPolicy,
    ScheduleDefinition,
    ScheduleExistsError,
    ScheduleNotFoundError,
    connect,
    create_schedule,
    delete_schedule,
    describe_schedule,
    list_schedule_ids,
    next_runs,
    schedule_id_for,
    set_schedule_paused,
    update_schedule,
)
from worker.config import WorkerSettings

pytestmark = pytest.mark.anyio


class Sandbox:
    """Creates schedules for the test and removes every one of them afterwards."""

    def __init__(self, client: Client) -> None:
        self.client = client
        self.task_queue = f"adr015-sched-{uuid.uuid4().hex}"
        self.created: list[str] = []

    def definition(self, **overrides: object) -> ScheduleDefinition:
        fields: dict[str, object] = {
            "organization_id": uuid.uuid4(),
            "workflow_id": uuid.uuid4(),
            "schedule_id": uuid.uuid4(),
            "name": "default",
            "cron": "0 9 * * MON-FRI",
            "timezone": "UTC",
            "enabled": True,
            "missed_policy": MissedPolicy.RUN_ONE,
            "catchup_window_seconds": 3600,
            "version_id": None,
            "trigger_input": {},
            "timeout_seconds": 3600,
        }
        fields.update(overrides)
        definition = ScheduleDefinition.model_validate(fields)
        self.created.append(definition.temporal_schedule_id)
        return definition

    async def create(self, definition: ScheduleDefinition) -> None:
        await create_schedule(self.client, definition, task_queue=self.task_queue)


@pytest.fixture
async def sandbox() -> AsyncIterator[Sandbox]:
    settings = WorkerSettings()
    box = Sandbox(await connect(settings.temporal_address, settings.temporal_namespace))
    yield box
    for schedule_id in box.created:
        await delete_schedule(box.client, schedule_id)


async def test_a_schedule_is_created_with_its_cron_timezone_and_workflow(sandbox: Sandbox) -> None:
    definition = sandbox.definition(cron="30 8 * * MON-FRI", timezone="Europe/London")

    await sandbox.create(definition)

    info = await describe_schedule(sandbox.client, definition.temporal_schedule_id)
    assert info.paused is False
    assert (info.cron, info.timezone) == ("30 8 * * MON-FRI", "Europe/London")
    assert info.workflow_type == SCHEDULED_WORKFLOW_NAME
    assert info.task_queue == sandbox.task_queue
    assert info.next_runs == next_runs(
        "30 8 * * MON-FRI",
        "Europe/London",
        after=dt.datetime.now(dt.UTC),
        count=len(info.next_runs),
    )


async def test_the_schedule_id_is_derived_from_organization_workflow_and_name() -> None:
    org, workflow = uuid.uuid4(), uuid.uuid4()

    assert schedule_id_for(org, workflow, "default") == f"schedule-{org}-{workflow}-default"
    assert schedule_id_for(org, workflow, "default") == schedule_id_for(org, workflow, "default")
    assert schedule_id_for(org, workflow, "default") != schedule_id_for(org, workflow, "weekly")
    assert schedule_id_for(org, workflow, "default") != schedule_id_for(
        uuid.uuid4(), workflow, "default"
    )


async def test_scheduling_the_same_workflow_and_name_twice_is_refused(sandbox: Sandbox) -> None:
    definition = sandbox.definition()
    await sandbox.create(definition)

    with pytest.raises(ScheduleExistsError):
        await sandbox.create(definition.model_copy(update={"cron": "0 10 * * *"}))

    info = await describe_schedule(sandbox.client, definition.temporal_schedule_id)
    assert info.cron == "0 9 * * MON-FRI"  # the first schedule is untouched


async def test_a_disabled_schedule_is_created_paused_and_can_be_enabled_and_disabled(
    sandbox: Sandbox,
) -> None:
    definition = sandbox.definition(enabled=False)
    await sandbox.create(definition)
    schedule_id = definition.temporal_schedule_id
    assert (await describe_schedule(sandbox.client, schedule_id)).paused is True

    await set_schedule_paused(sandbox.client, schedule_id, paused=False)
    assert (await describe_schedule(sandbox.client, schedule_id)).paused is False

    await set_schedule_paused(sandbox.client, schedule_id, paused=True)
    assert (await describe_schedule(sandbox.client, schedule_id)).paused is True


async def test_updating_a_schedule_changes_cron_and_timezone_and_keeps_one_schedule(
    sandbox: Sandbox,
) -> None:
    definition = sandbox.definition(timezone="UTC")
    await sandbox.create(definition)

    changed = definition.model_copy(
        update={"cron": "0 18 * * 5", "timezone": "Asia/Kolkata", "enabled": False}
    )
    await update_schedule(sandbox.client, changed)

    info = await describe_schedule(sandbox.client, definition.temporal_schedule_id)
    assert (info.cron, info.timezone, info.paused) == ("0 18 * * 5", "Asia/Kolkata", True)


async def test_updating_or_pausing_a_schedule_that_does_not_exist_is_reported(
    sandbox: Sandbox,
) -> None:
    missing = sandbox.definition()

    with pytest.raises(ScheduleNotFoundError):
        await update_schedule(sandbox.client, missing)
    with pytest.raises(ScheduleNotFoundError):
        await set_schedule_paused(sandbox.client, missing.temporal_schedule_id, paused=True)
    with pytest.raises(ScheduleNotFoundError):
        await describe_schedule(sandbox.client, missing.temporal_schedule_id)


async def test_a_deleted_schedule_is_gone_and_deleting_again_is_harmless(sandbox: Sandbox) -> None:
    definition = sandbox.definition()
    await sandbox.create(definition)

    await delete_schedule(sandbox.client, definition.temporal_schedule_id)
    await delete_schedule(sandbox.client, definition.temporal_schedule_id)

    with pytest.raises(ScheduleNotFoundError):
        await describe_schedule(sandbox.client, definition.temporal_schedule_id)
    await sandbox.create(definition)  # the id can be scheduled again after deletion


@pytest.mark.parametrize(
    ("cron", "timezone"),
    [
        ("30 2 14 3 *", "America/New_York"),  # nonexistent local time on 2027-03-14
        ("30 1 7 11 *", "America/New_York"),  # ambiguous local time on 2027-11-07
        ("*/30 1-3 14 3 *", "America/New_York"),  # a run of times across the spring gap
        ("*/30 0-2 7 11 *", "America/New_York"),  # a run of times across the fall overlap
        ("15 2 3 4 *", "Australia/Lord_Howe"),  # 30 minute DST shift
        ("0 9 * * MON-FRI", "Europe/London"),
        ("0 0 13 * 5", "UTC"),  # day-of-month AND day-of-week
        ("5/20 0 1 1 *", "UTC"),
    ],
)
async def test_the_server_side_preview_matches_what_temporal_will_run(
    sandbox: Sandbox, cron: str, timezone: str
) -> None:
    definition = sandbox.definition(cron=cron, timezone=timezone, enabled=False)
    await sandbox.create(definition)

    info = await describe_schedule(sandbox.client, definition.temporal_schedule_id)

    assert info.next_runs, "Temporal reports upcoming runs"
    expected = next_runs(cron, timezone, after=dt.datetime.now(dt.UTC), count=len(info.next_runs))
    assert info.next_runs == expected


async def test_reconcile_can_list_an_organizations_schedules_and_read_back_their_request(
    sandbox: Sandbox,
) -> None:
    org = uuid.uuid4()
    mine = sandbox.definition(organization_id=org, name="mine", late_grace_seconds=900)
    other = sandbox.definition(name="theirs")
    await sandbox.create(mine)
    await sandbox.create(other)

    ids = await list_schedule_ids(sandbox.client, f"schedule-{org}-")

    assert ids == [mine.temporal_schedule_id]
    info = await describe_schedule(sandbox.client, mine.temporal_schedule_id)
    assert info.request == mine.run_request()  # what reconcile compares with the row
