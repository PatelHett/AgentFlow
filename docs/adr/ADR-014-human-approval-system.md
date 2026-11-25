# ADR-014: Human approval system

- **Status:** Proposed (not implemented)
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

- [ ] Pause for approval; approval resumes; rejection prevents operation.
- [ ] Expired cannot execute; unauthorized cannot approve.
- [ ] Duplicate requests safe; cancellation while waiting; immutable history.

## Implementation notes

_To be completed after implementation._

## Test results

_To be completed after implementation (actual command output summary, not assumptions)._

## Known limitations

_To be completed after implementation._

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
