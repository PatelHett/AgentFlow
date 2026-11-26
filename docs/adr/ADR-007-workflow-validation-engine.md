# ADR-007: Workflow validation engine

- **Status:** Implemented (pending approval) - engine, plus the HTTP endpoint added with ADR-006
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
- [x] HTTP endpoint (completed in ADR-006): `POST /organizations/{org}/workflows/{workflow_id}/validate` runs the engine on a posted definition (Viewer+ may call it; org-scoped; nothing stored). Validation of a *stored version by id* is still not offered: the client posts the definition. Tested in `apps/api/tests/db/test_workflow_versions.py`.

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

- The HTTP endpoint (ADR-006) validates a posted definition with an EMPTY `ValidationContext`: no integration connection API exists yet, so nodes with `connection_id` report `MISSING_CREDENTIALS` until ADR-013 supplies connections. Validating a stored version by id is not offered.
- Edge type compatibility matches ports by name (edges carry no port ids); names present on only one side are not compared.
- Permission names per node type (`http.request`, `llm.invoke`) are provisional until the integrations ADR defines them; connection expiry/revocation is not modelled.
- Condition branch completeness (both `true` and `false` wired) is not checked; expression, URL and prompt contents are not parsed.
- Fixed in review: non-object nodes/edges and missing node `id` / edge `id`, `source`, `target` are now reported (`MALFORMED_ENTRY`, `MISSING_REQUIRED_FIELD`); only registered trigger types count as triggers; duplicate ids no longer make results order-dependent (their ports are not compared); cron accepts ASCII digits only and warns on never-firing dates; an invalid registry tool schema is `INVALID_TOOL_SCHEMA`, not an exception.
- A missing `connection_id` and a wrong-provider connection are only errors for node types the caller lists in `ValidationContext.node_connection_providers`; the API does not populate it yet (`action.http` and `agent.llm` need no connection by default), so those checks are inert in production until a policy defines per-type providers.
- Never-firing cron detection only covers day-of-month/month combinations (day-of-week `*`); other ports/ids ambiguity is not diagnosed beyond `DUPLICATE_ID`.

## Completion record

- Commit hash: see git log for branch `feature/adr-007-validation`
- Result: READY (engine); HTTP endpoint added in ADR-006
