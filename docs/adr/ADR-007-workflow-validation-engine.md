# ADR-007: Workflow validation engine

- **Status:** Proposed (not implemented)
- **Phase:** 2 – Workflow Studio
- **Priority:** Critical
- **Depends on:** ADR-005
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Implement deterministic backend validation, independent of any LLM, returning structured errors and warnings per workflow version.

## Context

Generated and hand-edited workflows must be proven valid before execution.

## Alternatives considered

- Validate only in the frontend: rejected, untrusted.
- LLM-assisted validation: rejected, non-deterministic.

## Consequences

- + Predictable, testable rules.
- - Rules must evolve with node types.

## Scope (requirements)

- Graph structure and node config schema validation.
- Edge compatibility, unreachable nodes, missing fields.
- Invalid trigger configuration, unsupported cycles.
- Integration references and permission availability (missing credentials).
- Issue format: code, severity, message, node_id, edge_id, suggested_resolution.
- Validation by workflow version; frontend integration.

## Acceptance tests

- [ ] Unit test per rule.
- [ ] Valid workflow; missing trigger; broken connection; unreachable node; missing credentials; incorrect input type; invalid configuration; unsupported cycle.
- [ ] Determinism: repeated runs yield identical output.

## Implementation notes

_To be completed after implementation._

## Test results

_To be completed after implementation (actual command output summary, not assumptions)._

## Known limitations

_To be completed after implementation._

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
