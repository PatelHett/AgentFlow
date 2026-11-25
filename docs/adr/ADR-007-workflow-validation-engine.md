# ADR-007: Workflow validation engine

- **Status:** Implemented (pending approval) - engine only; the HTTP endpoint is NOT yet done (see Known limitations)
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

- [x] Unit test per rule.
- [x] Valid workflow; missing trigger; broken connection; unreachable node; missing credentials; incorrect input type; invalid configuration; unsupported cycle.
- [x] Determinism: repeated runs yield identical output (also under shuffled node/edge order).
- [ ] HTTP endpoint / validation by stored workflow version: deferred until ADR-004 (auth) lands. Not done.

## Implementation notes

- Engine: `packages/workflow-validation-py` (`workflow_validation`), pure function `validate(workflow_definition, context) -> ValidationReport`. Depends on `workflow_schema`; import-linter forbids importing `app`/`worker`. Details and the rule/code table: `docs/architecture/workflow-validation.md`.
- Input is a raw mapping, because invalid graphs cannot be built as `WorkflowGraph`. Per-node config is checked with the ADR-005 Pydantic config models; Pydantic errors map to `MISSING_REQUIRED_FIELD` / `INVALID_NODE_CONFIG`.
- Context (`ValidationContext`) carries available `IntegrationConnection`s (id, provider, granted permissions). "By version" means the caller passes that version's definition.
- Issue format published: `ValidationIssue`, `ValidationReport`, `IssueCode` (`workflow_schema.validation_report`) are in `workflow.schema.json` and the generated TypeScript (`make schema`; drift tests unchanged and passing).
- Schema change to ADR-005: optional `connection_id` on `action.http` and `agent.llm` configs (default null), so integration references exist; `all-node-types.json` fixture updated for the round-trip.
- Output is totally ordered (errors first, code, node, edge, message); cycle detection is iterative Tarjan.
- Test seams (as confirmed): rule-by-rule through `validate()`, issue-format contract, determinism. The issue-contract tests were green on first run (the Pydantic model already enforces the shape), so they have no red phase.

## Test results

Run on branch `feature/adr-007-validation`:

- `uv run pytest packages apps/worker/tests`: 115 passed (37 new validation tests: 31 rules incl. parametrised, 3 contract, 3 determinism).
- `uv run pytest apps/api/tests --ignore=apps/api/tests/db`: 6 passed. DB tests not run (no Docker/Postgres needed or available).
- `ruff check .` and `ruff format --check .`: clean. `mypy` (both `make typecheck` runs): no issues (66 and 18 files). `lint-imports`: 6 contracts kept, 0 broken.
- `pnpm lint`, `pnpm typecheck`: clean. `pnpm test`: 13 + 2 passed (including the schema drift test). `pnpm check:cycles` (madge): no circular dependency.
- `python -m workflow_schema.generate --check`: up to date.

## Known limitations

- The HTTP endpoint (validate a stored workflow version via the API) is NOT implemented; deferred until ADR-004 (auth). Follow-up: add `POST` validate route that loads a version, builds `ValidationContext` from the caller's connections, and returns `ValidationReport`.
- Edge type compatibility matches ports by name (edges carry no port ids); names present on only one side are not compared.
- Permission names per node type (`http.request`, `llm.invoke`) are provisional until the integrations ADR defines them; connection expiry/revocation is not modelled.
- Condition branch completeness (both `true` and `false` wired) is not checked; expression, URL and prompt contents are not parsed.
- Missing-field detection covers `config` and config fields; other node/edge fields rely on `UNKNOWN_NODE_TYPE`/shape checks and are not individually diagnosed.

## Completion record

- Commit hash: see git log for branch `feature/adr-007-validation`
- Result: READY (engine); HTTP endpoint pending
