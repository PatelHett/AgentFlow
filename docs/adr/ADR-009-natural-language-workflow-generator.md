# ADR-009: Natural-language workflow generator

- **Status:** Implemented (pending approval)
- **Phase:** 3 – AI Intelligence
- **Priority:** Critical
- **Depends on:** ADR-007, ADR-008
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Use an LLM to generate a structured workflow proposal only; it is validated deterministically (ADR-007) and never executed without explicit user action.

## Context

Users describe automations in plain English; AI output is untrusted and must be constrained to registered node types.

## Alternatives considered

- Free-form code generation: rejected, unsafe.
- Auto-execute generated flows: rejected.

## Consequences

- + Fast authoring with safety boundary.
- - Quality varies; requires evaluation dataset.

## Scope (requirements)

- Accept natural-language descriptions; identify triggers, actions, conditions, agents.
- Generate schema-compatible graph using only registered node types with configs.
- Validate via ADR-007.
- Clarification questions on ambiguity.
- Explain each node; warn on unsupported integrations.
- User can edit before saving.

## Acceptance tests

- [x] Multiple workflow descriptions; ambiguous instructions; unsupported integrations.
- [x] Malformed LLM output; schema violations; prompt injection.
- [x] Deterministic validation; mocked LLM responses.
- [ ] Evaluation dataset of at least 30 requests (run with real model separately). The 36-case dataset, the mocked harness and the opt-in real-model script exist; the real-model run has NOT been performed (no API key available), so this stays open.

## Security considerations

- User text is untrusted.
- Reject unknown node types and tool names.
- Model output cannot override authorization.

## Implementation notes

- New shared package `packages/workflow-generator` (`workflow_generator`), depending on
  `agentflow_llm`, `workflow_schema`, `workflow_validation`; import-linter forbids it from
  importing `app`/`worker`. Design and trust model: `docs/architecture/generator.md`.
- `WorkflowGenerator.generate(description)` makes one `complete_structured` call against a strict
  schema (`ModelOutput`, unknown fields forbidden, node type a `Literal` of the 8 registered
  types), validates each node config with the ADR-005 config models, rejects `connection_id` and
  `model` in configs, assembles the canonical graph itself (category, ports, layout, edge ids) and
  attaches the ADR-007 report. Warnings come from the model plus a keyword backstop for known
  unsupported integrations.
- `POST /organizations/{org}/workflows/generate` (`app/api/generation.py`, `app/services/generation.py`):
  requires `workflow:write` (Editor+), persists nothing, 503 without an LLM provider key, 502 for
  unusable model output. Provider via `get_llm_provider` dependency (overridable in tests).
- Evaluation: `workflow_generator.evaluation` (36 cases, 6 metrics); `scripts/evaluate_real_model.py`
  is opt-in and never run by CI or by this implementation.
- Out-of-scope but required: `apps/api/pyproject.toml` now depends on the three workspace packages
  and `infrastructure/docker/api.Dockerfile` copies them (docker build not exercised here).

## Test results

Actual runs on this branch (Postgres on localhost:5433, no network/model calls):

- `uv run pytest packages/workflow-generator/tests`: 43 passed (behaviour 8, safety 32, evaluation 3).
- `uv run pytest apps/api/tests/db/test_workflow_generation_endpoint.py`: 14 passed.
- `uv run pytest` (full, including DB tests): 392 passed.
- Mocked evaluation (`python -m workflow_generator.evaluation`, 36 cases): schema_validity 1.000,
  trigger_correctness 0.963, node_correctness 0.939, edge_correctness 0.970, ambiguity_detection
  0.970, unsupported_rejection 1.000. Two cases are deliberately imperfect mocked models, so scores
  below 1.0 are expected. CI thresholds: schema 0.95, others 0.90.
- `ruff check`, `ruff format --check`: clean. `make typecheck` (both mypy runs + pnpm typecheck): clean.
  `lint-imports`: 8 contracts kept, 0 broken. `pnpm lint`, `pnpm test`, `pnpm check:cycles` (madge): pass.
- Real-model evaluation: NOT run.

## Known limitations

- Quality against a real model is unmeasured; mocked scores only prove the pipeline and scorer.
- Prompt injection is contained (strict schema, allow-list, no execution path), not detected: an
  injected request can still steer the model toward a different but schema-valid proposal, which
  is why the user must review before saving.
- The unsupported-integration backstop is keyword based (whole-word matching; an integration with a granted tool namespace such as `email.search` is not flagged): it can still false-positive (e.g. "email" used as a data field name) and misses integrations not in the list. Warnings are advisory.
- The delimiter tag is neutralised by repeated case-insensitive removal; other encodings of `<`/`>` are not canonicalised, which is acceptable because the block is data and the output is schema-constrained. Completion size is capped (`MAX_COMPLETION_TOKENS`), so a very large valid proposal can be cut off and rejected.
- Generated nodes take their ports from the canonical contract in `workflow_schema.ports` (a `payload` input and output per node; a trigger produces an object, an LLM a string, an approval a boolean, others `any`), the same table the editor uses; the editor's type check can therefore only reject a generated edge if that table says so, and the generated graphs in `packages/workflow-schema/fixtures/generated` are proven to open without connection errors. Ports are still generic: connections/credentials and models are never
  chosen (users set them in the editor), so http/LLM nodes may need them before running.
- No rate limiting, token budget or audit log for generation calls yet; a single attempt is made
  (no automatic repair/retry of invalid model output).
- The API Dockerfile change is untested by a real image build.

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
