# ADR-009: Natural-language workflow generator

- **Status:** Proposed (not implemented)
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

- [ ] Multiple workflow descriptions; ambiguous instructions; unsupported integrations.
- [ ] Malformed LLM output; schema violations; prompt injection.
- [ ] Deterministic validation; mocked LLM responses.
- [ ] Evaluation dataset of at least 30 requests (run with real model separately).

## Security considerations

- User text is untrusted.
- Reject unknown node types and tool names.
- Model output cannot override authorization.

## Implementation notes

_To be completed after implementation._

## Test results

_To be completed after implementation (actual command output summary, not assumptions)._

## Known limitations

_To be completed after implementation._

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
