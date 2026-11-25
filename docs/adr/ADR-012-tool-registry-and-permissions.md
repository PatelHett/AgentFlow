# ADR-012: Tool registry and permissions

- **Status:** Proposed (not implemented)
- **Phase:** 4 – Execution Engine
- **Priority:** Critical
- **Depends on:** ADR-010, ADR-011
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Every executable capability is a registered, typed, permission-checked tool registered only via trusted application code.

## Context

Prevents agents and generated workflows from performing unauthorized actions.

## Alternatives considered

- Dynamic user-defined tools: rejected for MVP.

## Consequences

- + Central enforcement and audit.
- - New capabilities require code changes.

## Scope (requirements)

- Tool metadata, input and output schemas.
- Organization-level permissions and execution-level authorization.
- Timeouts, invocation logs, idempotency, mock tools.
- Initial tools: HTTP (destination restricted), text transform, JSON extraction, email search, email summarization, calendar lookup.

## Acceptance tests

- [ ] Registration; input/output validation; unauthorized invocation.
- [ ] Organization isolation; timeout; idempotency; audit log; network restrictions.

## Security considerations

- No shell execution; SSRF protection; outbound allow-listing.
- Secrets never in prompts; credentials redacted from logs.
- Approval for sensitive side effects.

## Implementation notes

_To be completed after implementation._

## Test results

_To be completed after implementation (actual command output summary, not assumptions)._

## Known limitations

_To be completed after implementation._

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
