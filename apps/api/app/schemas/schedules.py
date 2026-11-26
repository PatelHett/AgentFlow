import datetime as dt
import uuid
from typing import Any

from pydantic import BaseModel, Field

from agentflow_execution import MissedPolicy

NAME_PATTERN = r"^[a-z0-9][a-z0-9-]{0,39}$"
DEFAULT_CATCHUP_WINDOW_SECONDS = 24 * 3600
DST_POLICY = (
    "Schedules run on their local wall clock. A local time that does not exist (clocks move "
    "forward) is skipped for that day and recorded as skipped in the schedule's history; a "
    "local time that happens twice (clocks move back) fires at both instants."
)


class ScheduleCreate(BaseModel):
    workflow_id: uuid.UUID
    name: str = Field(default="default", pattern=NAME_PATTERN)
    cron: str = Field(min_length=1, max_length=200)
    timezone: str = Field(default="UTC", min_length=1, max_length=64)
    enabled: bool = True
    missed_policy: MissedPolicy = MissedPolicy.RUN_ONE
    catchup_window_seconds: int = Field(default=DEFAULT_CATCHUP_WINDOW_SECONDS, gt=0)
    version_id: uuid.UUID | None = None  # default: the workflow's latest version at each run
    input: dict[str, Any] = Field(default_factory=dict)


class ScheduleUpdate(BaseModel):
    """Only the fields that are sent change. ``version_id: null`` means "latest" again."""

    cron: str | None = Field(default=None, min_length=1, max_length=200)
    timezone: str | None = Field(default=None, min_length=1, max_length=64)
    missed_policy: MissedPolicy | None = None
    catchup_window_seconds: int | None = Field(default=None, gt=0)
    version_id: uuid.UUID | None = None
    input: dict[str, Any] | None = None


class ScheduleResponse(BaseModel):
    id: uuid.UUID
    workflow_id: uuid.UUID
    workflow_version_id: uuid.UUID | None
    name: str
    cron: str
    timezone: str
    enabled: bool
    missed_policy: str
    catchup_window_seconds: int
    input: dict[str, Any]
    next_run_at: dt.datetime | None
    created_at: dt.datetime
    updated_at: dt.datetime


class PreviewRequest(BaseModel):
    cron: str = Field(min_length=1, max_length=200)
    timezone: str = Field(default="UTC", min_length=1, max_length=64)
    count: int = Field(default=5, ge=1, le=50)


class PreviewResponse(BaseModel):
    cron: str
    timezone: str
    next_runs: list[dt.datetime]
    # How daylight saving treats this schedule (always stated), and what it does within the
    # previewed runs: skipped (spring forward) and doubled (fall back) local times.
    dst_policy: str = DST_POLICY
    notes: list[str] = Field(default_factory=list)


class DriftItem(BaseModel):
    kind: str  # missing_in_temporal | differs | orphan_in_temporal
    temporal_schedule_id: str
    schedule_id: uuid.UUID | None
    detail: str
    repaired: bool


class ReconcileResponse(BaseModel):
    drift: list[DriftItem]
