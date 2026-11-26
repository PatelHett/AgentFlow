# ADR-010: AI agent runtime

- **Status:** Implemented (pending approval)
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

- [x] Successful execution; invalid structured output; tool permission denial.
- [x] Tool timeout; max iterations; provider failure.
- [x] Malformed input; output validation.

## Security considerations

- No host files, shell, or arbitrary network.
- Central authorization for tool calls; every invocation auditable.

## Implementation notes

- Shared package `packages/agent-runtime` (`agentflow_agents`), LangGraph pinned to 1.2.24, depends only on `agentflow_llm`. Import-linter contract forbids importing `app`/`worker`. No Temporal code. See `docs/architecture/agent-runtime.md`.
- The runtime reaches tools only through the injected `ToolGateway` port (authorize / invoke / audit); `FakeToolGateway` ships for tests, the real registry is ADR-012. Every invocation (succeeded, denied, timed out, failed) is audited.
- A run returns a serializable `AgentRunResult`; every failure raises a typed `AgentError` subclass carrying a serializable `AgentRunState`.
- Developed test-first at four confirmed seams: execution, tool authorization/audit, bounds/failures, usage tracking. Tests use only `MockProvider`.

## Test results

Run on the implementation branch:

- `uv run pytest packages/agent-runtime`: 26 passed.
- `uv run pytest --ignore=apps/api/tests/db`: 110 passed (the DB tests need Postgres and were not run).
- `ruff check` and `ruff format --check`: clean. `mypy` strict (both `make typecheck` runs): no issues.
- `lint-imports`: 6 contracts kept, 0 broken. `pnpm lint`, `pnpm typecheck`, `pnpm test`, `pnpm check:cycles` (madge): pass.

## Known limitations

- Tokens from a model reply that fails structured parsing are still not counted: `LLMStructuredOutputError` carries no usage and `packages/llm` was out of scope for the review fix (a strict xfail test marks it; fix = pass `usage` on the error in `parse_structured`).
- A tool failure or denial ends the run; the model is not given a chance to recover.
- One tool call per reasoning step; no parallel tool calls and no streaming.
- Token budgets and cost caps are not enforced, only reported.
- Tool results and the run input are fed back inside labelled `<untrusted_data>` blocks (JSON, `<`/`>` escaped, control characters stripped, size capped at 8,000 / 50,000 characters, truncation marked). There is still no secret redaction, and the block is a convention the model may ignore: it reduces, not removes, injection risk (see proposed ADR-031).
- A blocking synchronous tool handler can only be bounded by `FakeToolGateway` (runs sync handlers in a worker thread; the thread itself cannot be killed). The real ToolGateway must be async or do the same; the runtime cannot interrupt a gateway that blocks the event loop.
- Fixed in review: `recursion_limit` is derived from `max_iterations` (the installed LangGraph 1.2 default is already 10007, so the 25-step failure did not reproduce, but it is no longer version dependent); unexpected exceptions become `AgentInternalError` with state; authorize/audit failures are wrapped (audit failure never masks the primary error; after a successful call it fails closed); calls in flight at the overall timeout are audited `timed_out`; errors are picklable.
- The per-run LangGraph is built on every call and uses no checkpointer; persistence is the surrounding engine's job.

## Completion record

- Commit hash: see the branch tip of `feature/adr-010-agent-runtime`
- Result: READY (pending approval)
