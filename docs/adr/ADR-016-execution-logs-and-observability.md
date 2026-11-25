# ADR-016: Execution logs and observability

- **Status:** Proposed (not implemented)
- **Phase:** 5 – Safety and Automation
- **Priority:** High
- **Depends on:** ADR-011
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Provide workflow- and node-level history, structured logs, token/cost metrics, trace IDs and real-time updates via SSE or WebSockets.

## Context

Users must inspect every agent action; operators need debuggability.

## Alternatives considered

- Logs only in external tooling: rejected, users need in-product views.

## Consequences

- + Transparency and debugging.
- - Storage growth; redaction requirements.

## Scope (requirements)

- Execution and node history; durations; structured logs; failure reasons; retry history.
- Token usage; estimated cost; trace IDs.
- Real-time updates.

## Acceptance tests

- [ ] Logs correlate with executions; node status correct; useful failure info.
- [ ] Secrets redacted; real-time delivery; pagination; organization isolation.

## Implementation notes

_To be completed after implementation._

## Test results

_To be completed after implementation (actual command output summary, not assumptions)._

## Known limitations

_To be completed after implementation._

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
