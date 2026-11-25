# ADR-011: Durable workflow execution

- **Status:** Proposed (not implemented)
- **Phase:** 4 – Execution Engine
- **Priority:** Critical
- **Depends on:** ADR-007, ADR-010
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Temporal owns workflow lifecycle, retries, timers and long-running execution; external work happens only in activities.

## Context

Executions must survive restarts, support signals (approvals) and be resumable.

## Alternatives considered

- Celery/queue: rejected, no durable state machine.
- In-process executor: rejected.

## Consequences

- + Durability and replay.
- - Determinism constraints on workflow code.

## Scope (requirements)

- Workflow and activity definitions executing validated versions.
- Status tracking: PENDING, RUNNING, WAITING_APPROVAL, COMPLETED, FAILED, CANCELLED.
- Retries, timeouts, cancellation, signals.
- Persisted execution history; resumption after worker restart.
- Stable workflow IDs; idempotent activities; duplicate delivery safe; version-aware.

## Acceptance tests

- [ ] Successful execution; activity retry; activity timeout.
- [ ] Worker restart; cancellation; duplicate execution prevention.
- [ ] State persistence; long-running resumption.

## Security considerations

- No nondeterministic network/DB calls inside workflow code.

## Implementation notes

_To be completed after implementation._

## Test results

_To be completed after implementation (actual command output summary, not assumptions)._

## Known limitations

_To be completed after implementation._

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
