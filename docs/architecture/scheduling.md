# Workflow scheduling (ADR-015)

Recurring runs use Temporal Schedules. The API stores each schedule in Postgres and mirrors it into one Temporal Schedule; Temporal fires it, and every fire runs through the ADR-011 interpreter.

## Pieces

| Piece                                                   | Where                                                                  | Role                                                                                                   |
| ------------------------------------------------------- | ---------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| `cron` (`next_runs`, `parse_cron`)                      | `packages/execution-contract/agentflow_execution/cron.py`              | Pure cron + timezone + DST arithmetic, shared by API preview and worker                                |
| `scheduling` (`ScheduleDefinition`, `decide_fire`, ids) | `.../scheduling.py`                                                    | Message shapes, `schedule_id_for(org, workflow, name)`, missed-run decision                            |
| `schedule_client`                                       | `.../schedule_client.py`                                               | Temporal client helpers: create, update, pause/unpause, delete, describe, trigger, backfill            |
| `ScheduledRunWorkflow`, `record_scheduled_execution`    | `apps/worker/worker/workflows/scheduled.py`, `activities/scheduled.py` | One scheduled fire: decide, record the `workflow_executions` row, start `ExecutionWorkflow` as a child |
| `ScheduleService`, `/schedules` router                  | `apps/api/app/services/schedules.py`, `app/api/schedules.py`           | CRUD, enable/disable, preview, run now, history; `ScheduleBackend` port with `TemporalScheduleBackend` |
| `workflow_schedules`                                    | Alembic `0005`                                                         | The schedule record; `workflow_executions.schedule_id` / `scheduled_for` link every run to it          |

## Identity and duplicate prevention

The Temporal schedule id is `schedule-<organization_id>-<workflow_id>-<name>` (name defaults to `default`, so one workflow can have several named schedules). Temporal rejects a second create with the same id (`ScheduleExistsError`), and a partial unique index (`organization_id, workflow_id, name` where `deleted_at IS NULL`) rejects it in the database (HTTP 409). If Temporal has a schedule but the database has no row (a create that died half way) the next create takes it over.

## A fire, step by step

1. Temporal starts `ScheduledRunWorkflow` with the schedule's `ScheduledRunRequest` (cron, timezone, policy, input, optional pinned version). The workflow id is `<schedule id>-run-<scheduled time>`.
2. The workflow derives `execution_id = uuid5(workflow id)` and reads the instant the run was due (`TemporalScheduledStartTime`) and its own clock.
3. Activity `record_scheduled_execution` calls `decide_fire` and generates a fresh `trace_id` (in the activity, never in workflow code), then the store, in one transaction: admits the fire against the plan (`agentflow_execution.quota.execution_refusal`, the same code and subscription-row lock as the API's manual runs), inserts the row (`trigger_type = 'schedule'`, `schedule_id`, `scheduled_for`, `trace_id`; PENDING, or CANCELLED with error `MissedSchedule`, `QuotaExceeded` (with resource, limit, used, plan) or `WorkflowArchived` when dropped) and records any daylight-saving gap since the previous occurrence (below). The insert is `ON CONFLICT DO NOTHING`, a retry returns the same row, with the first attempt's trace id, and is not admitted twice.
4. If the run executes, the workflow starts `ExecutionWorkflow` as a child with id `execution-<execution_id>` (ids are never reused), carrying the trace id (so events and steps share it), with `ParentClosePolicy.ABANDON` (terminating the scheduled-run workflow does not kill the execution) and an execution timeout of the run's timeout (24 h if none) plus 5 minutes as a backstop. If the child is cancelled the result is `CANCELLED`, otherwise a failed child is `FAILED`; the interpreter has already written the row. From here it is the ordinary ADR-011 path: `load_plan` re-validates the exact version and refuses an invalid one.

The version is the schedule's pinned version, or the workflow's latest version at fire time. The API validates it (ADR-007 engine) on create, on pinning a version and on enable (HTTP 422 otherwise).

## Missed-schedule policies

A run is on time if the worker picks it up within `late_grace_seconds` of the instant it was due (the workflow clock at its first task, so a backlogged worker counts as late). The grace is deployment configuration, `AGENTFLOW_SCHEDULE_LATE_GRACE_SECONDS` (default 300 s), put into every schedule when it is created, updated or reconciled. Otherwise it is late (worker down, backlog) and the policy decides:

| Policy              | Late run                                                                              |
| ------------------- | ------------------------------------------------------------------------------------- |
| `skip`              | dropped                                                                               |
| `run_one` (default) | runs only if it is the most recent due occurrence; older ones are dropped             |
| `catch_up`          | runs, if it is within `catchup_window_seconds` (default 24 h); older ones are dropped |

For `run_one` and `catch_up`, a run older than the catch-up window is dropped too. Dropped runs are `CANCELLED` rows (error type `MissedSchedule`, with the reason), so the history shows what did not run. Temporal's own catch-up window (for a Temporal server outage) is set from the same values: the window, or 10 s (the minimum) for `skip`. Recovery after downtime creates one row per fire, never two: the execution id comes from the fire's workflow id.

## Cron and daylight saving

Five fields (minute hour day-of-month month day-of-week), `*`, lists, ranges, `/step`, month and weekday names, weekday 7 = Sunday. Chosen behaviour, matching what Temporal does for the same expression and verified against a real server for the DST cases:

- **Day-of-month and day-of-week must both match** (Friday the 13th is `0 0 13 * 5`). Classic Vixie cron uses OR; Temporal uses AND.
- **Non-existent local time** (spring forward, e.g. 02:30 on 2027-03-14 in New York): the run is skipped for that day. It is not shifted to 03:00. Temporal fires nothing for it, so the next fire of the schedule looks back to the previous occurrence and records each gap time since then as a `CANCELLED` row, error `DstSkipped`, once (id derived from schedule and instant); it appears in the history and does not count toward quota. `scheduled_for` is the gap time read with the pre-change offset. Gaps before the schedule was created are ignored.
- **Ambiguous local time** (fall back, e.g. 01:30 on 2027-11-07 in New York): the schedule fires at both instants, EDT and then EST. The preview lists both. This is Temporal's behaviour and is not de-duplicated. Both choices are stated in every preview response (`dst_policy`), and `notes` names the skipped and doubled dates inside the previewed runs.
- Schedules are evaluated in their IANA timezone; a daily 09:00 keeps its wall clock across DST changes. All instants in the API are UTC. 30-minute shifts (Lord Howe) work.
- An expression that can never fire (`0 0 30 2 *`) is rejected (422).

## API

Under `/organizations/{organization_id}/schedules`. Viewer and up read; Editor and up write (create, PATCH, enable, disable, delete, run now); another organization's schedule or workflow is 404; Temporal unavailable is 503 and nothing is stored.

| Method and path                 | Purpose                                                                                       |
| ------------------------------- | --------------------------------------------------------------------------------------------- |
| `POST /`                        | Create (`workflow_id`, `name`, `cron`, `timezone`, `enabled`, policy, window, version, input) |
| `GET /`, `GET /{id}`            | List (optional `workflow_id`), read (includes `next_run_at`)                                  |
| `PATCH /{id}`                   | Edit cron, timezone, policy, window, version, input; Temporal follows                         |
| `POST /{id}/enable`, `/disable` | Unpause / pause in Temporal                                                                   |
| `DELETE /{id}`                  | Delete the Temporal schedule and soft-delete the row                                          |
| `GET /{id}/preview?count=N`     | Next N (1-50) run instants in UTC, computed server side                                       |
| `POST /preview`                 | Same for a candidate cron and timezone, without creating anything                             |
| `POST /{id}/run`                | Run now: a manual ADR-011 execution linked to the schedule (works while disabled)             |
| `GET /{id}/executions`          | Scheduled-execution history, newest first (`limit`, `offset`)                                 |
| `POST /reconcile?repair=true`   | Compare the organization's rows with Temporal; repair or (`repair=false`) only report drift   |

Every mutation (create, PATCH, enable, disable, delete) changes Temporal before it commits, so a failed commit undoes the Temporal change (a deleted schedule is recreated, an update or pause is reverted); PATCH, enable, disable and delete lock the schedule row. Reconcile finds three kinds of drift (`missing_in_temporal`, `differs`, `orphan_in_temporal` for this organization's id prefix) and makes Temporal match the database. Not a background job, and an orphan check can race a create that has not committed yet.

## Tests

- `apps/worker/tests/scheduling/test_schedule_semantics.py`: cron, daily and weekly schedules, timezones, DST, preview.
- `.../test_temporal_schedules.py`: real Temporal: create, update, enable, disable, delete, duplicate refused, and preview equals Temporal's own next runs.
- `.../test_missed_runs.py`: real Temporal and Postgres: on-time fire through the interpreter, the three policies, catch-up window, no duplicates after restart.
- `apps/api/tests/db/test_schedule_api.py`: roles, organization isolation, validation, duplicates, run now, history, commit-failure compensation, row lock, reconcile, DST notes, configured grace.
- `.../test_scheduled_trace_and_quota.py` (worker, real Temporal + Postgres + the real API on the same database): trace ids in history and events, quota refusals (monthly, concurrent, tokens) and the lock under parallel connections, child parent-close/timeout/cancel, DST-skipped rows, grace for a backlogged worker.
