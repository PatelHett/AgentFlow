# AI agent runtime (ADR-010)

Shared uv workspace package `packages/agent-runtime` (import name `agentflow_agents`). It depends only on `agentflow_llm`, pydantic and LangGraph (pinned `1.2.24`). An import-linter contract forbids it from importing `app` or `worker`, so the API (ADR-009) and the worker (ADR-011) can both use it without importing each other. Temporal never appears in this package: it runs ONE agent step; the surrounding workflow engine orchestrates and persists.

## Interface

```python
agent = Agent(config=AgentConfig(...), provider=LLMProvider, gateway=ToolGateway,
              input_schema=InModel, output_schema=OutModel)
result = await agent.run({"...": "..."})      # AgentRunResult[OutModel], serializable
```

- `AgentConfig`: name, system prompt, task prompt, `allowed_tools`, `max_iterations` (LLM reasoning steps, default 5), `timeout_seconds` (whole run, default 60), `tool_timeout_seconds` (per tool call, default 10), optional model. ADR-020 adds optional `temperature`, `max_tool_calls` (a call beyond it raises `AgentMaxToolCallsError` before the tool runs; default none) and `max_retries` (re-ask after a malformed reply or a transient provider error, never a Tool call; default 0). The `agent.run` executor sets them from the Agent Version (see `agents.md`).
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

A call is blocked, audited as `denied`, and raises `AgentToolPermissionError` when the tool is not in the agent's `allowed_tools` or the gateway refuses it. Otherwise it is invoked under the per-tool timeout and audited as `succeeded`, `timed_out` or `failed`. Every attempt reaches `audit`, including a call cancelled in flight by the overall timeout (`timed_out`). A failing `authorize` denies the call; a failing `audit` never masks the primary error (after a _successful_ call it fails closed with `AgentToolError`). `FakeToolGateway` runs synchronous handlers in a worker thread so a blocking handler cannot evade the timeouts.

### Untrusted data blocks

Tool results and the run input reach the model only as

```
<untrusted_data kind="tool_result" tool="NAME">
{compact JSON}
</untrusted_data>
```

(`kind="input"` for the input, no `tool`). The JSON is ASCII (so no raw control characters), `<` and `>` are escaped as `\u003c`/`\u003e` so content cannot forge the closing tag, control and format characters are stripped from strings, and the text is capped (8,000 characters for a result, 50,000 for the input) with a `...[truncated N characters]` marker. The system prompt tells the model the content is data, not instructions. A non-serialisable result is an `AgentToolError`, audited `failed`. No redaction is done. `FakeToolGateway` (register handlers, `deny`, `invocations`, `audit_log`) is shipped for tests. The runtime itself has no file system, shell or network access; the only side-effect path is the gateway.

## Delegation (ADR-025)

The runtime is unchanged apart from one label rule: a Tool whose name starts with `agent.` is a delegate Agent and its result is rendered with the `delegate` Untrusted Content source. Delegation itself is a gateway Tool (`worker.agent_run.DelegatingGateway`), see `docs/architecture/agents.md`.

## Evaluator runs (ADR-027)

The runtime is unchanged. The worker runs an Evaluator as an ordinary Agent whose output schema is `EvaluatorVerdict`; the output under evaluation reaches it inside an ADR-031 `delegate` block. See [agents](agents.md).

## Errors

All derive from `AgentError`, which carries `state` (an `AgentRunState` snapshot: iterations, usage, tool audit, error type/message) so the engine can persist failed runs too.

| Error                                      | Cause                                                              |
| ------------------------------------------ | ------------------------------------------------------------------ |
| `AgentInputError`                          | input does not match the input schema (no model call made)         |
| `AgentInvalidOutputError`                  | reply is not a valid step, or final output fails the output schema |
| `AgentToolPermissionError`                 | tool not allowed, not registered, or denied by the gateway         |
| `AgentToolTimeoutError` / `AgentToolError` | tool exceeded its timeout / raised                                 |
| `AgentMaxIterationsError`                  | no final output within `max_iterations` LLM calls                  |
| `AgentMaxToolCallsError`                   | more tool calls than the Agent's `max_tool_calls` (ADR-020)        |
| `AgentTimeoutError`                        | overall run timeout                                                |
| `AgentProviderError`                       | LLM provider failed (after the provider's own retries)             |
| `AgentInternalError`                       | any other unexpected exception inside the run                      |

Errors are picklable (they rebuild from their attributes), so they cross process/Temporal boundaries with `state` and `tool` intact. `MockAgent.run` takes the same arguments as `Agent.run` (`trace_id`).

## Tests

`packages/agent-runtime/tests`, anyio, only `MockProvider` (never a real model), four seams: execution, tool authorization and audit, bounds and failures, usage tracking.
