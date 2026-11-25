# ADR-015: Workflow scheduling

- **Status:** Proposed (not implemented)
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

- [ ] Daily and weekly schedules; timezones; DST transitions.
- [ ] Disabled schedules; updates; duplicate prevention; downtime recovery.

## Implementation notes

_To be completed after implementation._

## Test results

_To be completed after implementation (actual command output summary, not assumptions)._

## Known limitations

_To be completed after implementation._

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
