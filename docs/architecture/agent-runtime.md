# AI agent runtime (ADR-010)

Shared uv workspace package `packages/agent-runtime` (import name `agentflow_agents`). It depends only on `agentflow_llm`, pydantic and LangGraph (pinned `1.2.24`). An import-linter contract forbids it from importing `app` or `worker`, so the API (ADR-009) and the worker (ADR-011) can both use it without importing each other. Temporal never appears in this package: it runs ONE agent step; the surrounding workflow engine orchestrates and persists.

## Interface

```python
agent = Agent(config=AgentConfig(...), provider=LLMProvider, gateway=ToolGateway,
              input_schema=InModel, output_schema=OutModel)
result = await agent.run({"...": "..."})      # AgentRunResult[OutModel], serializable
```

- `AgentConfig`: name, system prompt, task prompt, `allowed_tools`, `max_iterations` (LLM reasoning steps, default 5), `timeout_seconds` (whole run, default 60), `tool_timeout_seconds` (per tool call, default 10), optional model.
- The model answers every step with JSON: `{"action":"tool","tool":...,"arguments":{...}}` or `{"action":"final","output":{...}}`, validated through `LLMProvider.complete_structured`. The final output is validated against the agent's output schema.
- LangGraph graph per run: `reason -> (tool? act -> reason : end)`. Bounds are enforced around and inside the graph.
- `AgentRunResult`: status, validated output, iterations, aggregated `AgentUsage` (calls, prompt/completion tokens, estimated cost; cost becomes `None` if any call had an unknown price) and the tool audit records. Restore with `AgentRunResult[OutModel].model_validate_json(...)`.
- `MockAgent`: same `run` contract, canned output, no model.

## Tool gateway port (implemented by ADR-012)

```python
class ToolGateway(Protocol):
    async def authorize(self, agent: str, call: ToolCall) -> ToolDecision
    async def invoke(self, agent: str, call: ToolCall) -> dict[str, Any]
    async def audit(self, agent: str, record: ToolAuditRecord) -> None
```

A call is blocked, audited as `denied`, and raises `AgentToolPermissionError` when the tool is not in the agent's `allowed_tools` or the gateway refuses it. Otherwise it is invoked under the per-tool timeout and audited as `succeeded`, `timed_out` or `failed`. Every attempt reaches `audit`. `FakeToolGateway` (register handlers, `deny`, `invocations`, `audit_log`) is shipped for tests. The runtime itself has no file system, shell or network access; the only side-effect path is the gateway.

## Errors

All derive from `AgentError`, which carries `state` (an `AgentRunState` snapshot: iterations, usage, tool audit, error type/message) so the engine can persist failed runs too.

| Error                                      | Cause                                                              |
| ------------------------------------------ | ------------------------------------------------------------------ |
| `AgentInputError`                          | input does not match the input schema (no model call made)         |
| `AgentInvalidOutputError`                  | reply is not a valid step, or final output fails the output schema |
| `AgentToolPermissionError`                 | tool not allowed, not registered, or denied by the gateway         |
| `AgentToolTimeoutError` / `AgentToolError` | tool exceeded its timeout / raised                                 |
| `AgentMaxIterationsError`                  | no final output within `max_iterations` LLM calls                  |
| `AgentTimeoutError`                        | overall run timeout                                                |
| `AgentProviderError`                       | LLM provider failed (after the provider's own retries)             |

## Tests

`packages/agent-runtime/tests`, anyio, only `MockProvider` (never a real model), four seams: execution, tool authorization and audit, bounds and failures, usage tracking.
