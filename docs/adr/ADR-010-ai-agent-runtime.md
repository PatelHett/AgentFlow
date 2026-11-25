# ADR-010: AI agent runtime

- **Status:** Proposed (not implemented)
- **Phase:** 3 – AI Intelligence
- **Priority:** Critical
- **Depends on:** ADR-008
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Use LangGraph for bounded agent reasoning and controlled tool invocation inside a single agent step; orchestration stays in Temporal.

## Context

Agents need structured input/output, limits and auditable tool use without arbitrary host or network access.

## Alternatives considered

- Hand-rolled loop: rejected, reinvents state graphs.
- LLM as scheduler: rejected.

## Consequences

- + Clear separation of reasoning vs orchestration.
- - LangGraph dependency.

## Scope (requirements)

- Agent configuration; input/output schemas; system and task prompts.
- Bounded loops; timeout and iteration limits.
- Registered tool invocation only; structured output.
- Model usage tracking.
- State persisted by the surrounding execution system.
- Mock agent for tests.

## Acceptance tests

- [ ] Successful execution; invalid structured output; tool permission denial.
- [ ] Tool timeout; max iterations; provider failure.
- [ ] Malformed input; output validation.

## Security considerations

- No host files, shell, or arbitrary network.
- Central authorization for tool calls; every invocation auditable.

## Implementation notes

_To be completed after implementation._

## Test results

_To be completed after implementation (actual command output summary, not assumptions)._

## Known limitations

_To be completed after implementation._

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
