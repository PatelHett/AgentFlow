# ADR-008: LLM provider abstraction

- **Status:** Proposed (not implemented)
- **Phase:** 3 – AI Intelligence
- **Priority:** Critical
- **Depends on:** ADR-001
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Define a provider-independent LLM interface with an OpenAI implementation, structured output, streaming, retries, cost tracking, and a mock provider.

## Context

Avoid vendor lock-in and make AI behavior testable deterministically in CI.

## Alternatives considered

- Call OpenAI SDK directly: rejected, couples business logic.
- Third-party gateway: deferred.

## Consequences

- + Swappable providers; deterministic tests.
- - Lowest-common-denominator risk in interface.

## Scope (requirements)

- Common provider interface; OpenAI provider.
- Structured JSON output; streaming.
- Configurable model selection; timeouts; retry on transient errors.
- Token and cost tracking; request correlation IDs.
- Mock provider for tests.

## Acceptance tests

- [ ] Provider contract tests.
- [ ] Structured output validation.
- [ ] Streaming.
- [ ] Timeout and rate-limit handling.
- [ ] Invalid response handling.
- [ ] Mock provider.
- [ ] Token usage accounting.

## Security considerations

- API keys never exposed to the frontend; never logged.

## Implementation notes

_To be completed after implementation._

## Test results

_To be completed after implementation (actual command output summary, not assumptions)._

## Known limitations

_To be completed after implementation._

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
