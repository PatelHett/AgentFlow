# ADR-017: Usage limits and billing

- **Status:** Proposed (not implemented)
- **Phase:** 6 – Product Completion
- **Priority:** Medium
- **Depends on:** ADR-016
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Meter usage per organization and enforce quotas server-side, behind a billing-provider abstraction.

## Context

SaaS requires plans, limits and cost control for LLM usage.

## Alternatives considered

- Client-side limits: rejected.

## Consequences

- + Cost control.
- - Webhook idempotency needed.

## Scope (requirements)

- Free and paid plans; track executions, tokens, integrations, concurrency.
- Quotas; billing abstraction; usage dashboards.
- Server-side enforcement; idempotent billing webhooks.

## Acceptance tests

- [ ] Quota enforcement; usage aggregation; concurrency accounting.
- [ ] Webhook signature validation; duplicate webhooks; plan changes; organization isolation.

## Implementation notes

_To be completed after implementation._

## Test results

_To be completed after implementation (actual command output summary, not assumptions)._

## Known limitations

_To be completed after implementation._

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
