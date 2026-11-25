# ADR-005: Workflow data model

- **Status:** Proposed (not implemented)
- **Phase:** 2 – Workflow Studio
- **Priority:** Critical
- **Depends on:** ADR-003
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Represent workflows as a versioned directed acyclic graph of typed nodes and edges, defined by one canonical JSON Schema with generated Python models and TypeScript types.

## Context

The editor, validator, generator and execution engine must all agree on one contract. Versions must be immutable snapshots.

## Alternatives considered

- Linear step list: rejected, cannot express branching.
- Allow cycles: deferred, MVP rejects them.
- Separate schemas per consumer: rejected, drift risk.

## Consequences

- + Single source of truth across languages.
- - Schema evolution needs versioning discipline.

## Scope (requirements)

- Nodes, directed edges, node config schemas.
- Workflow versions.
- Categories: trigger, action, condition, agent.
- Typed input/output contracts.
- Node metadata and execution configuration.
- Graph reference validation.
- Prevent invalid version updates.
- JSON serialization/deserialization.
- MVP node types: trigger.manual, trigger.schedule, action.http, action.transform, condition.branch, agent.llm, approval.human.

## Acceptance tests

- [ ] Valid graphs deserialize.
- [ ] Invalid node types rejected.
- [ ] Duplicate node IDs rejected.
- [ ] Invalid edge references rejected.
- [ ] Version snapshots cannot be modified.
- [ ] Round trips preserve data.
- [ ] Cycles rejected.

## Notes

- No UI in this ADR. Deliver JSON Schema, Python models and TypeScript types.

## Implementation notes

_To be completed after implementation._

## Test results

_To be completed after implementation (actual command output summary, not assumptions)._

## Known limitations

_To be completed after implementation._

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
