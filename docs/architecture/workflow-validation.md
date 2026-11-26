# Workflow validation engine (ADR-007)

A pure, deterministic validator: `validate(workflow_definition, context) -> ValidationReport`.
No LLM, network, database or environment access.

```text
workflow_validation (packages/workflow-validation-py)   <- the engine, depends on workflow_schema
workflow_schema.validation_report                        <- ValidationIssue / ValidationReport / IssueCode
        | make schema
workflow.schema.json -> src/generated/workflow.ts        <- published to the frontend
```

`workflow_validation` must not import `app` or `worker` (import-linter contract).

## Interface

```python
from workflow_validation import IntegrationConnection, ValidationContext, validate

context = ValidationContext(connections=(
    IntegrationConnection(id="crm-prod", provider="crm", permissions=frozenset({"http.request"})),
))
report = validate(version.graph_json, context)   # raw dict: invalid workflows still parse
```

- `workflow_definition` is a raw mapping (parsed JSON), not a `WorkflowGraph`: cyclic or dangling
  graphs cannot be built as models, but they are what the engine must diagnose.
- Validating a workflow version means the caller passes that version's definition.
- The context is the only outside knowledge: available connections and the permissions they grant.

## Report format

`ValidationReport { valid, error_count, warning_count, issues[] }`; each issue has `code`,
`severity` (`error` | `warning`), `message`, `node_id`, `edge_id` (nullable) and
`suggested_resolution`. `valid` is true when there are no errors; warnings never block.
Issues are totally ordered (errors first, then code, node id, edge id, message), so output does not
depend on node or edge order in the input.

## Rules

| Code                      | Severity | Meaning                                                                                                                                                                |
| ------------------------- | -------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `MALFORMED_ENTRY`         | error    | `nodes`/`edges` is not a list, or an entry is not an object (never silently dropped)                                                                                   |
| `INVALID_TOOL_SCHEMA`     | error    | A registered tool's input schema is not a valid JSON Schema (platform defect; arguments are not checked)                                                               |
| `MISSING_TRIGGER`         | error    | No registered trigger node (`trigger.manual`, `trigger.schedule`); unknown `trigger.*` types do not count                                                              |
| `BROKEN_CONNECTION`       | error    | Edge endpoint is not an existing node                                                                                                                                  |
| `INVALID_EDGE`            | error    | Edge into a trigger, or a `source_handle` other than `true`/`false` on a condition                                                                                     |
| `DUPLICATE_ID`            | error    | Repeated node or edge id                                                                                                                                               |
| `UNREACHABLE_NODE`        | error    | Not reachable from any trigger (not reported when there is no trigger)                                                                                                 |
| `UNSUPPORTED_CYCLE`       | error    | One issue per cycle (strongly connected component), self-loops included                                                                                                |
| `UNKNOWN_NODE_TYPE`       | error    | Type not in the ADR-005 catalogue                                                                                                                                      |
| `MISSING_REQUIRED_FIELD`  | error    | Missing `config` or a required config field (message names the `config.<path>`); node `id`, edge `id`/`source`/`target` missing                                        |
| `INVALID_NODE_CONFIG`     | error    | Config value invalid for the node type, wrong category, or unknown node field                                                                                          |
| `INVALID_TRIGGER_CONFIG`  | error    | `trigger.schedule`: bad five-field cron (ASCII digits only) or unknown IANA timezone; warning for a date that never occurs (`0 0 31 2 *`)                              |
| `INCOMPATIBLE_EDGE_TYPES` | error    | Same-named ports on an edge have incompatible types                                                                                                                    |
| `UNFED_INPUT`             | warning  | Required input that no incoming edge's source outputs (by name)                                                                                                        |
| `MISSING_CREDENTIALS`     | error    | `config.connection_id` not among the context's connections, or (for node types listed in `ValidationContext.node_connection_providers`) missing or of another provider |
| `MISSING_PERMISSION`      | error    | Connection lacks the node type's permission (`action.http`: `http.request`, `agent.llm`: `llm.invoke`), or an `action.tool` tool is not enabled for the organization   |
| `UNKNOWN_TOOL`            | error    | `action.tool` names a tool that is not registered (ADR-012)                                                                                                            |
| `INVALID_TOOL_ARGUMENTS`  | error    | Literal `action.tool` arguments violate the tool's input schema (values are never echoed)                                                                              |

Type compatibility: equal types, `any` on either side, or `integer` produced for `number`.
`connection_id` (optional) was added to the `action.http` and `agent.llm` configs for this. A node type only _requires_ a connection when the caller lists it in `ValidationContext.node_connection_providers` (type -> allowed providers); by default none does. Duplicate node ids make ports ambiguous, so type/feed checks skip those ids (`DUPLICATE_ID` reports them) and the result never depends on array order.

## Not implemented yet

`POST /organizations/{org}/workflows/{workflow_id}/validate` (added with ADR-006) runs the engine on a posted raw definition and returns the `ValidationReport`. Viewer and above may call it; it is organization-scoped and stores nothing. The context holds the organization's active connections and (ADR-012) the registered tools with the organization's grants (`ToolInfo`). Validating a stored version by id is not offered.

## Node catalog and References (ADR-019)

| Code                                                                   | Severity | Meaning                                                                                                                                                    |
| ---------------------------------------------------------------------- | -------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `DEPRECATED_NODE`                                                      | warning  | `agent.llm`; the resolution says to upgrade to `agent.run`                                                                                                 |
| `MULTIPLE_OUTPUT_NODES` / `OUTPUT_NODE_HAS_SUCCESSOR` / `OUTPUT_UNFED` | error    | More than one `output` node; an edge leaves an `output` node; an `output` node has no incoming edge                                                        |
| `UNKNOWN_AGENT_VERSION` / `AGENT_VERSION_NOT_VISIBLE`                  | error    | `agent.run` names a version that does not exist / belongs to another organization. Skipped when `ValidationContext.agent_versions` is `None` (the default) |
| `UNKNOWN_REFERENCE_ROOT`                                               | error    | Root is not `nodes`, `item` or `payload`                                                                                                                   |
| `REFERENCE_UNKNOWN_NODE` / `REFERENCE_UNKNOWN_PORT`                    | error    | Node does not exist / is not `nodes.<id>.output.<port>` / the port is not declared                                                                         |
| `REFERENCE_FORWARD`                                                    | error    | Node is not upstream, is one of several triggers (use `payload`), or may be skipped (not on every path after a Branch)                                     |
| `REFERENCE_NOT_PURE`                                                   | error    | Anything but a path: operator, call, filter, computed or negative index, unterminated `{{`, uppercase field name                                           |
| `REFERENCE_TOO_DEEP`                                                   | error    | More than 8 segments under `.output` (or under `payload`)                                                                                                  |
| `REFERENCE_TYPE_MISMATCH`                                              | error    | A whole-value Reference to a declared port whose type does not fit the tool argument's JSON Schema `type`                                                  |
| `REFERENCE_LIMIT_EXCEEDED`                                             | error    | More than 20 References in one node, or one Reference longer than 256 characters (a code added by this implementation)                                     |
| `ITEM_OUTSIDE_FOR_EACH`                                                | error    | `item` used outside a For-Each body (`check_references(for_each_body=...)` receives the ids of all body nodes, see ADR-024 below)                          |

Evaluator rules (ADR-027, `evaluator_rules.py`): `EVALUATOR_NOT_FOUND`, `EVALUATOR_NESTED`, `EVALUATOR_SENSITIVE_TOOL`, `EVALUATOR_NO_STRUCTURED_OUTPUT`, `RUBRIC_INVALID`, `EVALUATOR_SAME_AGENT` (error: same version; warning: another version of the same Agent) and the warning `EVALUATOR_BUDGET_TIGHT`. `agent_version_ids` also returns the Evaluator ids, and `AgentVersionInfo` carries the facts the rules need (agent id, archived, delegation, sensitive tools, structured output, token budget). The Evaluator adds no edge, so the cycle rule is unchanged.

References are scanned only in `action.tool.arguments` and `agent.run.inputs` (strings, also nested in lists and objects; `{"expr": ...}` values are the Expression language and skipped). Implementation: `workflow_validation/references.py` (grammar `parse_reference`, shared with the worker) and `catalog_rules.py`.

Declared ports: a node's `outputs` are _closed_ when they name ports other than the uniform `payload` (Presets, `agent.run` presets, the `output` node which has none); referencing an undeclared port is `REFERENCE_UNKNOWN_PORT`. Nodes with only the uniform `payload` port (or none) are _open_: their output is free-form data and any first key is accepted. An input named `payload` counts as fed by any incoming edge, so named-port sources do not raise `UNFED_INPUT`. Literal arguments are schema-checked as before; arguments holding a Reference are treated like `{"expr"}` ones.

## Control flow rules (ADR-024)

`workflow_validation/control_flow.py`. `flatten()` produces a flat view (top-level nodes, all body nodes, body edges, synthetic `for_each -> entry` and `exit -> successor` edges) used by the node, tool, separation, connection, reachability and Reference rules, so body nodes get every existing check; cycles, structure and the rules below run per level. `agent_version_ids` also reads body nodes.

| Code                                                                      | Severity | Meaning                                                                                                                                                                                                          |
| ------------------------------------------------------------------------- | -------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `UNSUPPORTED_CYCLE`                                                       | error    | Any cycle, also inside a For-Each body                                                                                                                                                                           |
| `BRANCH_MISSING_ELSE` / `BRANCH_DUPLICATE_CASE` / `BRANCH_HANDLE_UNKNOWN` | error    | A Branch with `cases` has no `else` edge / a repeated or reserved case name / an edge handle that is neither a case nor `else`. The two-way form keeps `INVALID_EDGE` for a bad handle and needs no `false` edge |
| `JOIN_TOO_FEW_INPUTS` / `JOIN_TOO_MANY_INPUTS`                            | error    | Fewer than 2 or more than 20 incoming edges                                                                                                                                                                      |
| `JOIN_INVALID_POLICY`                                                     | error    | Policy is not `all`, `any` or `optional` (the generic config error for `policy` is suppressed)                                                                                                                   |
| `JOIN_WITHOUT_FANOUT`                                                     | error    | The incoming paths share no common fan-out ancestor (a Branch ancestor also counts for `any`)                                                                                                                    |
| `JOIN_REQUIRED`                                                           | error    | A non-Join, non-`output` node receives the paths of a fan-out (added by this implementation: the ADR says the validator "requires a Join")                                                                       |
| `IMPLICIT_JOIN`                                                           | warning  | An `output` node receives fan-out paths (an implicit `all` Join)                                                                                                                                                 |
| `FANOUT_TOO_WIDE`                                                         | error    | More than 10 outgoing edges from a non-Branch node (added by this implementation)                                                                                                                                |
| `FOR_EACH_UNBOUNDED`                                                      | error    | `max_items` not an integer 1-100, `items` is not exactly one Reference, or it names a declared port that is not an array. An omitted `max_items` means the default 20                                            |
| `FOR_EACH_CONCURRENCY_TOO_HIGH`                                           | error    | `concurrency` over 5                                                                                                                                                                                             |
| `NESTING_TOO_DEEP`                                                        | error    | For-Each nested deeper than 2                                                                                                                                                                                    |
| `FOR_EACH_BODY_INVALID`                                                   | error    | Not exactly one entry and one exit, more than 20 nodes, a trigger or `output` node in the body, or an edge that crosses the body boundary (also from a top-level edge)                                           |
| `ITEM_OUTSIDE_FOR_EACH`                                                   | error    | `item` outside a body (ADR-019 rule, now fed with the body ids)                                                                                                                                                  |

More than 10 Branch cases fails the config model (`INVALID_NODE_CONFIG`). Run-time checks (list length, non-list items, item size, caps) are in `execution.md`.
