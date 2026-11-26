"""Names and message shapes for scheduled runs (ADR-015). Pure data: no I/O, no Temporal."""

import datetime as dt
import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from agentflow_execution.cron import next_runs

SCHEDULED_WORKFLOW_NAME = "ScheduledRunWorkflow"
# Temporal refuses catch-up windows shorter than this, so "skip" uses it.
MIN_CATCHUP_WINDOW_SECONDS = 10
DEFAULT_CATCHUP_WINDOW_SECONDS = 24 * 3600
# A fire that starts later than this after its scheduled instant counts as late (missed).
DEFAULT_LATE_GRACE_SECONDS = 60
_RUN_NAMESPACE = uuid.UUID("6f1d6a3e-5a39-4a53-9d0c-0b6b6c8e15a0")


class MissedPolicy(StrEnum):
    """What to do with a scheduled run that could not start on time (worker or server downtime).

    * ``skip``: late runs are dropped (recorded as skipped); only on-time runs execute.
    * ``run_one``: of the late runs, only the most recent one executes.
    * ``catch_up``: every late run executes, as long as it is inside the catch-up window.
    """

    SKIP = "skip"
    RUN_ONE = "run_one"
    CATCH_UP = "catch_up"


def schedule_id_for(organization_id: uuid.UUID, workflow_id: uuid.UUID, name: str) -> str:
    """The stable Temporal schedule id: one (organization, workflow, name), one schedule."""
    return f"schedule-{organization_id}-{workflow_id}-{name}"


def scheduled_execution_id(run_workflow_id: str) -> uuid.UUID:
    """The execution id of one scheduled fire, derived from the id of the run's Temporal workflow.

    Temporal appends the scheduled time to the workflow id of each fire, so every fire has its
    own id and a retried or replayed fire derives the same execution id again: no duplicate run.
    """
    return uuid.uuid5(_RUN_NAMESPACE, run_workflow_id)


def dst_skipped_execution_id(schedule_id: uuid.UUID, instant: dt.datetime) -> uuid.UUID:
    """The execution id of the record of a run that daylight saving skipped: one per (schedule,
    instant), so every later fire that notices the gap derives the same id."""
    return uuid.uuid5(_RUN_NAMESPACE, f"{schedule_id}/dst-skipped/{instant.isoformat()}")


class _Message(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ScheduledRunRequest(_Message):
    """The argument of every scheduled fire: all it needs, so the workflow reads no database."""

    organization_id: uuid.UUID
    workflow_id: uuid.UUID
    schedule_id: uuid.UUID
    version_id: uuid.UUID | None = None  # None: the workflow's latest version at fire time
    trigger_input: dict[str, Any] = Field(default_factory=dict)
    cron: str
    timezone: str
    missed_policy: MissedPolicy = MissedPolicy.RUN_ONE
    catchup_window_seconds: int = Field(default=DEFAULT_CATCHUP_WINDOW_SECONDS, gt=0)
    late_grace_seconds: int = Field(default=DEFAULT_LATE_GRACE_SECONDS, ge=0)
    timeout_seconds: int | None = Field(default=None, gt=0)


class ScheduleDefinition(_Message):
    """A schedule as the API stores it and as it is mirrored into a Temporal Schedule."""

    organization_id: uuid.UUID
    workflow_id: uuid.UUID
    schedule_id: uuid.UUID
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")
    cron: str
    timezone: str
    enabled: bool = True
    missed_policy: MissedPolicy = MissedPolicy.RUN_ONE
    catchup_window_seconds: int = Field(default=DEFAULT_CATCHUP_WINDOW_SECONDS, gt=0)
    late_grace_seconds: int = Field(default=DEFAULT_LATE_GRACE_SECONDS, ge=0)
    version_id: uuid.UUID | None = None
    trigger_input: dict[str, Any] = Field(default_factory=dict)
    timeout_seconds: int | None = Field(default=None, gt=0)

    @property
    def temporal_schedule_id(self) -> str:
        return schedule_id_for(self.organization_id, self.workflow_id, self.name)

    def run_request(self) -> ScheduledRunRequest:
        return ScheduledRunRequest(
            organization_id=self.organization_id,
            workflow_id=self.workflow_id,
            schedule_id=self.schedule_id,
            version_id=self.version_id,
            trigger_input=self.trigger_input,
            cron=self.cron,
            timezone=self.timezone,
            missed_policy=self.missed_policy,
            catchup_window_seconds=self.catchup_window_seconds,
            late_grace_seconds=self.late_grace_seconds,
            timeout_seconds=self.timeout_seconds,
        )


@dataclass(frozen=True)
class FireDecision:
    run: bool
    reason: str | None = None  # why a late run was dropped


def decide_fire(
    request: ScheduledRunRequest, scheduled_for: dt.datetime, now: dt.datetime
) -> FireDecision:
    """Whether a scheduled run that starts at ``now`` for instant ``scheduled_for`` executes.

    A run within ``late_grace_seconds`` of its instant is on time and always executes. A later
    one was missed (the worker or Temporal was unavailable) and the missed-schedule policy
    decides; a run outside the catch-up window is never executed.
    """
    lag = now - scheduled_for
    if lag <= dt.timedelta(seconds=request.late_grace_seconds):
        return FireDecision(run=True)
    if request.missed_policy is MissedPolicy.SKIP:
        return FireDecision(run=False, reason="the run was missed and the policy is skip")
    if lag > dt.timedelta(seconds=request.catchup_window_seconds):
        return FireDecision(run=False, reason="the run is older than the catch-up window")
    if request.missed_policy is MissedPolicy.RUN_ONE:
        [following] = next_runs(request.cron, request.timezone, after=scheduled_for, count=1)
        if following <= now:
            return FireDecision(run=False, reason="a more recent missed run replaces this one")
    return FireDecision(run=True)
