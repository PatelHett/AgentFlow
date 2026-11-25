# ADR-005: Workflow data model

- **Status:** Implemented (pending approval)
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

- [x] Valid graphs deserialize.
- [x] Invalid node types rejected.
- [x] Duplicate node IDs rejected.
- [x] Invalid edge references rejected.
- [x] Version snapshots cannot be modified.
- [x] Round trips preserve data.
- [x] Cycles rejected.

## Notes

- No UI in this ADR. Deliver JSON Schema, Python models and TypeScript types.

## Implementation notes

- **Single source of truth:** Pydantic models in `packages/workflow-schema-py/workflow_schema/models.py` (a uv workspace package importable by both `apps/api` and `apps/worker`, which still never import each other; import-linter forbids it importing either app).
- **Generated artifacts (committed):** `packages/workflow-schema/schema/workflow.schema.json` (`python -m workflow_schema.generate`) and `packages/workflow-schema/src/generated/workflow.ts` (`json-schema-to-typescript`). `make schema` regenerates both. Drift is caught by `test_committed_schema_matches_models` (pytest) and `tests/drift.test.ts` (vitest).
- **Model:** frozen, `extra="forbid"` models; `WorkflowGraph` (schema_version "1.0", nodes, edges), a discriminated union of seven node types, typed `inputs`/`outputs` (`PortField`), `NodeMetadata` (label, description, canvas position), `ExecutionConfig` (timeout, max attempts, backoff), per-type config models, `WorkflowVersion` snapshot and `validate_version_update`.
- **Graph rules** (model validator): unique node ids, unique edge ids, edge endpoints must exist, no cycles (Kahn's algorithm; self-loops count as cycles). The TypeScript `validateWorkflowGraph` (Ajv + the same rules) applies identical checks.
- **Version rules:** a new version must be the same workflow, exactly `previous + 1`, and not older than the previous one. Snapshots are immutable: frozen models and tuples instead of lists.
- **Decision:** `approval.human` has category `action` (spec lists only trigger/action/condition/agent).
- Shared fixtures live in `packages/workflow-schema/fixtures/{valid,invalid/structural,invalid/semantic}`. Structural invalids are rejected by JSON Schema itself; semantic ones (duplicate ids, bad references, cycles) need code, so they are checked by the Python and TypeScript validators only.

## Test results

Actual runs on this branch (no Docker or database needed):

- `uv run pytest`: 36 passed (26 in `packages/workflow-schema-py`, 10 existing ADR-001/002 tests).
- `pnpm test` (vitest): 13 passed in `@agentflow/workflow-schema` (contract and drift), 2 passed in `@agentflow/web`.
- `uv run ruff check .` and `ruff format --check .`: clean. `make typecheck` (mypy strict + `tsc`): clean.
- `uv run lint-imports`: 4 contracts kept, 0 broken. `pnpm lint`: clean. `pnpm check:cycles` (madge): no circular dependencies.

## Known limitations

- `approval.human` node config is minimal (prompt only); approver routing and timeouts belong to ADR-014.
- HTTP node config has no headers/body/auth yet (kept immutable and simple); extend with ADR-012/013.
- Expressions (`transform`, `branch`) are plain strings; their syntax is validated in ADR-007, as are port-type compatibility across edges and "at least one trigger".
- JSON Schema cannot express unique ids, edge references or acyclicity; consumers must use the Python models or the TS `validateWorkflowGraph`.
- Immutability is model-level only. `model_copy(update=...)` bypasses validation, and database-level protection of stored versions belongs to ADR-003 integration.
- Persisting versions, the API surface and the editor are out of scope. `apps/api` and `apps/worker` do not yet declare a dependency on `agentflow-workflow-schema`; the first consumer adds it.
- Schema version is `1.0`; future changes need a new `schema_version` and migration.

## Completion record

- Commit hash: _see git log on `feature/adr-005-workflow-schema`_
- Result: READY (pending approval)
