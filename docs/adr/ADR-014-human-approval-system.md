# ADR-014: Human approval system

- **Status:** Implemented (pending approval)
- **Phase:** 5 – Safety and Automation
- **Priority:** Critical
- **Depends on:** ADR-011, ADR-012
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Sensitive operations require explicit human approval; workflows pause durably via Temporal and resume via signals.

## Context

Agents may prepare actions (e.g. an email reply) but must not perform side effects without consent.

## Alternatives considered

- Polling approvals: rejected, signals are native.

## Consequences

- + Durable, auditable gating.
- - Expiry and cancellation edge cases.

## Scope (requirements)

- Approval request records; states pending/approved/rejected/expired.
- Pause and resume via signals.
- Show requested action and context.
- Record approver identity and timestamps; org authorization.
- Expiration; duplicate decision prevention; audit logging.

## Acceptance tests

- [x] Pause for approval; approval resumes; rejection prevents operation.
- [x] Expired cannot execute; unauthorized cannot approve.
- [x] Duplicate requests safe; cancellation while waiting; immutable history.

## Implementation notes

Full description: [docs/architecture/approvals.md](../architecture/approvals.md).

- **Interpreter**: `approval.human` is supported. A handler raises `ApprovalNeededError`; the workflow creates the request (`request_approval` activity), sets the Execution and step to `WAITING_APPROVAL`, waits for the `approval.decided` signal or the expiry timer, and after every wake-up reads the decision back from the database (`settle_approval`). The signal is only a wake-up; the workflow also re-checks every 5 minutes.
- **Outcomes**: approved continues; rejected fails the Execution with `ApprovalRejected`; expiry fails it with `ApprovalExpired`; cancellation (or timeout) while waiting closes the request as `expired` and the Execution as `CANCELLED`/`FAILED`. No new statuses.
- **Data**: migration `0008` (down_revision `0007`) extends `approval_requests` (`requested_by_id`, `tool_name`, `arguments_digest`, `consumed_at`) and adds the immutability trigger `trg_approval_requests_guard` (decided rows cannot change or be deleted; only `consumed_at` may be set once on an approved row).
- **API**: `GET /organizations/{org}/approvals`, `GET .../{id}`, `POST .../{id}/approve|reject`. Editors and up read; only Admins and Owners decide; cross-organization is 404; the requester cannot approve their own request unless no other Admin/Owner exists. First decision wins under a row lock (`409` with `approval_already_decided` / `approval_expired`). Untrusted content is returned as redacted JSON data flagged `content_trust: "untrusted"`.
- **Tool gateway (ADR-012)**: `ToolRunner.needs_approval` plus `PostgresApprovalVerifier`: a sensitive Tool call pauses for approval bound to the exact execution, tool and arguments digest; the grant is approved, unexpired (`expires_at`), unused and single use (atomic conditional UPDATE). The `ApprovalVerifier.verify` port gained `execution_id`.
- **Audit and events (ADR-016)**: `approval.requested|expired` (system), `approval.approved|rejected` (user, approver id and decision time); events for pause (`WAITING_APPROVAL`), resume (`RUNNING`) and `approval.decided`.
- **Quotas (ADR-017)**: a waiting Execution still counts as concurrent (`PENDING`, `RUNNING`, `WAITING_APPROVAL`).
- **Shared files touched**: only the ADR index row in `docs/adr/README.md`. `AGENTFLOW_APPROVAL_TTL_SECONDS` (worker, default 24 h) needs no compose change.
- **Repository change**: `ApprovalRequestRepository` is now append-only (no update/delete); the generic CRUD and tenant-update/delete repository tests no longer include approvals (replaced by a read/lock isolation test).

## Test results

Run in this worktree against the shared dev Postgres (throwaway databases) and Temporal time-skipping:

- `uv run pytest` (with `AGENTFLOW_DATABASE_URL`, restart tests excluded): 848 passed. `apps/worker/tests/restart` (real worker processes, dev Temporal): 1 passed.
- Plain `uv run pytest apps/api -q` with no `AGENTFLOW_*` exported (a worktree `.env` supplies the URL): 388 passed.
- `ruff check`, `ruff format --check`: clean. `mypy` (both runs of `make typecheck`): no issues (207 and 68 files). `lint-imports`: 11 contracts kept. `pnpm lint`, `typecheck`, `test` (70 passed), `check:cycles`: clean.
- New tests by seam: workflow pause, resume, rejection, tool gating, expiry and cancellation (`apps/worker/tests/approvals`, 8 tests); the same on real Postgres plus audit rows and the verifier (`test_approval_persistence.py`, 9 cases); authorization, isolation, duplicates, late decision, untrusted data, audit (`test_approval_api.py`, 13 cases); immutability (`test_approval_history.py`, 8 cases).
- `make test-infra` was not run: no Docker files changed.

## Known limitations

- A grant is consumed when the tool call starts. If the handler then fails retryably BEFORE a result is stored, the retry finds the grant used and the Execution fails with `ToolDenied`; a new approval needs a new run (safe over convenient). If the call succeeded and its idempotent result was stored, a retry replays that result without needing the grant (the runner checks the replay first), so an approved POST is exactly-once across a worker crash. The window between consuming the grant and storing the result remains: the side effect may have happened and is not repeated.
- The approver sees the complete arguments (credentials redacted, never truncated) together with the digest and byte size of the full arguments the grant binds. Arguments above 64 KiB are refused with `ApprovalArgumentsTooLargeError` (the execution fails as `ToolDenied`, no request is created). Redacted values (secret-looking keys, non-allow-listed header values) cannot be reviewed by the approver.
- A grant is valid until the request's `expires_at`, not for a separate shorter window.
- Approval waits are re-checked every 5 minutes, so a lost signal can delay a resume by up to 5 minutes. The API-to-Temporal signal path is tested with a fake signaler; the worker side is tested on Temporal's time-skipping environment, not on a live server with the API.
- A pending request past `expires_at` is shown as `expired` but only recorded as such by the workflow timer (or cancellation). Expiry in the API (list, read, decide, `decided_at`) uses the database clock like the worker; the application clock no longer takes part in the decision.
- No approver routing, delegation, quorum or notification (email/Slack); no UI (frontend not in scope). Request context is stored redacted but still holds upstream data until retention exists.
- The concurrent-decision race is protected by a row lock and tested with parallel connections on a throwaway Postgres (exactly one winner, the rest get `approval_already_decided`); the test drives `ApprovalService` directly, not the HTTP layer.
- Approval history has no retention job.

## Completion record

- Commit hash: _see git log on feature/adr-014-approvals_
- Result: READY (pending approval)
