# ADR-015: Workflow scheduling

- **Status:** Implemented (pending approval)
- **Phase:** 5 – Safety and Automation
- **Priority:** High
- **Depends on:** ADR-011
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Use Temporal Schedules (or a controlled service on top) for cron-based, timezone-aware execution.

## Context

Core use case is recurring automation (e.g. weekdays at 9 AM).

## Alternatives considered

- External cron: rejected, duplicates durability.

## Consequences

- + Reliable schedules.
- - DST and missed-run policy complexity.

## Scope (requirements)

- Cron expressions; timezone-aware; enable/disable; edit; next-run preview.
- Prevent duplicate scheduling; track history; manual runs.
- DST handling; missed-schedule policies.

## Acceptance tests

- [x] Daily and weekly schedules; timezones; DST transitions. (Seam 1, plus a cross-check of the DST cases against what a real Temporal server reports.)
- [x] Disabled schedules; updates; duplicate prevention; downtime recovery. (Seams 2, 3 and 4. Downtime means worker downtime and late runs; an outage of the Temporal server itself is not tested, see limitations.)

## Implementation notes

Full description: [docs/architecture/scheduling.md](../architecture/scheduling.md).

- **Temporal Schedules** do the firing (no separate scheduler). One AgentFlow schedule is one Temporal Schedule with the stable id `schedule-<org>-<workflow>-<name>`; Temporal refuses a second create with the same id, and a partial unique index on `workflow_schedules` (live rows) does the same in the database.
- **Each fire** starts `ScheduledRunWorkflow`, which records a `workflow_executions` row (`trigger_type = 'schedule'`, `schedule_id`, `scheduled_for`) and then runs the ADR-011 `ExecutionWorkflow` as a child for the validated version. The execution id is derived from the fire's workflow id, so retries and replays never create a second run.
- **Cron/DST semantics** live in `agentflow_execution.cron` (pure, shared by the API preview and the worker). They mirror Temporal: day-of-month AND day-of-week; a non-existent local time is skipped that day; an ambiguous local time fires at both instants.
- **Quota and trace id at fire time.** The recording activity admits the fire with `agentflow_execution.quota.execution_refusal` (shared with the API), generates the trace id, and records skipped-by-DST fires; see docs/architecture/scheduling.md.
- **Missed-schedule policies** (`skip`, `run_one`, `catch_up` with a catch-up window) are decided by `decide_fire` inside the record activity from the instant the run was due (Temporal's `TemporalScheduledStartTime`) and the workflow clock. Dropped runs are kept as `CANCELLED` rows with error type `MissedSchedule`.
- **API** (`/organizations/{org}/schedules`): create, list, get, PATCH, enable, disable, delete, preview (stored schedule and candidate), run now (ADR-011 path, linked to the schedule) and history. Editor and up write, Viewer reads, cross-organization access is 404.
- **Migration** `0005` (down revision `0003`): table `workflow_schedules`, columns `schedule_id` and `scheduled_for` on `workflow_executions`.
- New dependency: `tzdata==2026.6` (pinned, already in the lock file) for the IANA database on slim images.

## Test results

Run on this branch against the dev Postgres (localhost:5433) and dev Temporal (localhost:7233):

- `uv run pytest` (full suite, DB tests included): 597 passed.
- Scheduling seams: seam 1 semantics 35 passed; seam 2 Temporal Schedules (real server) 15 passed; seam 3 missed runs and recovery (real Temporal, real Postgres, in-process worker) 6 passed; seam 4 API 28 passed. A mutation check (late runs always executed) made 3 of the 6 seam 3 tests fail.
- `ruff check` and `ruff format --check`: clean. `mypy` strict, both runs of `make typecheck`: no issues (161 and 43 source files). `lint-imports`: 10 contracts kept. `pnpm lint`, `typecheck`, `test` (70 tests) and `check:cycles`: passed. `make test-infra` not run: no Docker file was changed.
- The API's `TemporalScheduleBackend` (create, duplicate refused, update, unpause, describe, delete twice) was exercised once by hand against the dev Temporal; the committed API tests use a recording fake.

## Known limitations

- **Ambiguous local times run twice.** At a fall-back overlap Temporal fires a schedule at both instants (a daily 01:30 runs twice on that day). The preview states this (`dst_policy`) and names the affected dates (`notes`). AgentFlow does not de-duplicate them.
- **Skipped local times are recorded by the next fire.** Temporal never fires a time that spring-forward removes, so nothing exists to record it at the time. The next fire of the schedule notices the gap and writes a `CANCELLED` row (`DstSkipped`) for it, once. Consequences: the record appears only when a later fire happens (a disabled schedule records nothing), a gap before the schedule's `created_at` is ignored, and the row's `scheduled_for` is the gap time read with the pre-change offset (02:30 EST on 2026-03-08 is 07:30 UTC).
- Cron is the five-field form only (no seconds, no `@daily`). Preview and Temporal agree on the tested expressions and DST cases; any other Temporal difference would show up as a preview mismatch.
- The overlap policy is fixed to SKIP: if a run is still executing when the next is due, Temporal skips that fire (it is not recorded as an execution).
- Lateness is measured when the worker first picks the fire up (the workflow's clock at its first task), so a backlogged worker makes fires late. A fire counts as on time within the grace, set by the deployment (`AGENTFLOW_SCHEDULE_LATE_GRACE_SECONDS`, default 300 s) and applied to every schedule when it is created or next updated or reconciled; there is no per-schedule grace and it is not stored in the database. A backlog longer than the grace under `skip` still drops runs.
- Temporal-side catch-up for a Temporal server outage uses the catch-up window (10 s for `skip`); that path is not tested, only worker downtime and backfilled late runs.
- Database and Temporal are not one transaction. Create, update, enable, disable and delete write the row in a savepoint (update, enable, disable and delete also lock the row), call Temporal, then commit; if the commit fails Temporal is put back (the undo can itself fail: it is logged). `POST /schedules/reconcile` (Editor and up; `?repair=false` to only report) compares the organization's rows with Temporal and recreates, overwrites or deletes to match the database. It is on demand, not a background job, and an orphan check can race a create whose row has not committed yet, so run it when idle.
- **Scheduled fires are admitted against the plan** (ADR-017) with the same code as manual runs; a refused fire is a `CANCELLED` row (`QuotaExceeded`), never retried or queued. A burst of recovered runs (`catch_up`) on a plan with few concurrent runs is therefore partly refused.
- The scheduled-run workflow starts the execution with `ParentClosePolicy.ABANDON` and an execution timeout (the run's timeout, or 24 h, plus 5 minutes) as a backstop; a cancelled execution is reported as `CANCELLED`.
- If the workflow or version a schedule points at no longer exists when a fire runs, `ScheduledRunWorkflow` fails and no execution row is written. Archived workflows record a `CANCELLED` row (`WorkflowArchived`).
- Deleted schedules are soft-deleted; their history is not readable through the API after deletion.
- No frontend for schedules; the API is the only surface.
- Revision `0005` branches from `0003`; the merge must linearize the Alembic chain.

## Completion record

- Commit hash: see the final report (recorded on the branch `feature/adr-015-scheduling`)
- Result: READY
