# Workflow schema (ADR-005)

One canonical contract for the editor, validator, generator and execution engine.

```text
workflow_schema (Pydantic, packages/workflow-schema-py)   <- source of truth
        | python -m workflow_schema.generate
packages/workflow-schema/schema/workflow.schema.json      <- committed JSON Schema (2020-12)
        | json-schema-to-typescript
packages/workflow-schema/src/generated/workflow.ts        <- committed TypeScript types
```

Run `make schema` after changing the models or `workflow_schema/ports.py` (the canonical port contract per node type, also rendered to `src/generated/port-contracts.ts`). Stale artifacts fail pytest and vitest.

## Shape

- `WorkflowGraph`: `schema_version` ("1.0"), `nodes`, `edges`.
- Node: `id`, `type`, `category`, `config` (typed per node type), `inputs`/`outputs` (lists of `{name, type, required}`), `metadata` (`label`, `description`, canvas `position`), `execution` (`timeout_seconds`, `max_attempts`, `retry_backoff_seconds`).
- Edge: `id`, `source`, `target`, optional `source_handle` (e.g. the branch output of a condition).
- `WorkflowVersion`: `workflow_id`, `version`, `graph`, `created_at`; frozen snapshot.

| Node type                                                          | Category  |
| ------------------------------------------------------------------ | --------- |
| `trigger.manual`, `trigger.schedule`, `trigger.webhook`            | trigger   |
| `action.http`, `action.tool`, `action.transform`, `approval.human` | action    |
| `condition.branch`                                                 | condition |
| `agent.llm`                                                        | agent     |

Data types for contracts: string, number, integer, boolean, object, array, any.

## Rules

Rejected: unknown node types or fields, category not matching type, duplicate node or edge ids, edges to unknown nodes, cycles (including self-loops), and version updates that are not exactly `previous + 1` of the same workflow without going back in time. JSON Schema covers the structural rules; unique ids, references and acyclicity are enforced by the Python models and `validateWorkflowGraph` (TypeScript).

## Usage

- Python (API or worker): `from workflow_schema import WorkflowGraph`; `WorkflowGraph.model_validate_json(text)` / `graph.model_dump_json()`.
- TypeScript: `import { validateWorkflowGraph, type WorkflowGraph } from "@agentflow/workflow-schema"`.
- Shared fixtures for all conformance tests: `packages/workflow-schema/fixtures/`.

## Webhook trigger (ADR-028)

`trigger.webhook` has an empty `config` (the URL, secret and limits belong to the `webhooks` table, not to the version), no inputs and one output port `payload` (object). A webhook can be created only for a Workflow Version with exactly one such node. See [webhooks](webhooks.md).

## Tool node (ADR-012)

`action.tool` config: `tool` (registered tool name, `^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$`), `arguments` (object; a value is a literal or `{"expr": "<expression>"}` resolved by the worker), optional `connection_id`. Whether the tool exists and the arguments fit its schema is a semantic question answered by the validator, see `tools.md`.

## Validation report and connection reference (ADR-007)

`ValidationIssue`, `ValidationReport` and `IssueCode` live in `workflow_schema.validation_report` and are in the same JSON Schema `$defs` / generated TypeScript. `action.http` and `agent.llm` configs gained an optional `connection_id` (integration reference). See `workflow-validation.md`.

## Node catalog (ADR-019)

Two node types were added without touching the existing ones:

- `output` (category `output`, a new `NodeCategory` value): names the Execution result. Config is empty, it has one `payload` input and **no outputs** (`ports.py`). At most one per workflow.
- `agent.run` (category `agent`): config `{agent_version_id, inputs, evaluator?}`. It names an immutable Agent Version (ADR-020), never the live Agent, and holds no tool list. `inputs` values are literals or References. `evaluator` is an opaque object here; ADR-027 defines it.

`agent.llm` is unchanged and still valid; the validator warns `DEPRECATED_NODE`. `action.tool` is unchanged apart from `arguments` values, which may now hold References (`{{ nodes.<id>.output.<port> }}`, `{{ payload.<field> }}`). New Tools are data (a registered name plus typed ports), never schema. The new `IssueCode` values and the new node types are part of the committed JSON Schema and generated TypeScript (`make schema`).

## Control flow (ADR-024)

- `NodeCategory.CONTROL` and two node types: `control.join` (`config.policy`: `all` default, `any`, `optional`) and `control.for_each` (`items`: a Reference to a list, `max_items` 1-100 default 20, `concurrency` 1-5 default 1, `on_item_failure`: `fail_fast` default or `continue`, `body`: `{nodes, edges}` of ordinary typed nodes). The body is stored inside the node, acyclic, with exactly one entry (no incoming body edge) and one exit; it may not contain a trigger or an `output` node and may contain one more For-Each (depth 2). Both new types take `payload: any` and produce `payload: object`.
- `condition.branch` config is either `{expression}` (two-way, handles `true`/`false`) or `{cases: [{name, expression}]}` (1 to 10 cases; name `^[a-z][a-z0-9_]{0,31}$`, `else` reserved); in the second form the edge handles are the case names and a mandatory `else`.
- `WorkflowEdge.optional` (default false, serialised only when true) marks an incoming edge of a Join as optional.
- Body node ids are unique across the whole graph. Step keys of body nodes are `<for_each>[<i>]/<node>`.
