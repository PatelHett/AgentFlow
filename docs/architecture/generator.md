# Natural-language workflow generator (ADR-009)

Turns a plain-English description into a **proposal**: a workflow graph in the canonical ADR-005
schema plus explanations, warnings, clarification questions and the ADR-007 validation report.
A proposal is never saved and never executed; the user edits it and saves it through the normal
workflow endpoints.

```text
POST /organizations/{org}/workflows/generate      apps/api (auth, org scope, Editor+)
        -> GenerationService                       app/services/generation.py
        -> WorkflowGenerator.generate(description) packages/workflow-generator (workflow_generator)
              -> LLMProvider.complete_structured   agentflow_llm (ADR-008; MockProvider in tests)
              -> assemble_graph                    canonical nodes, ports, layout
              -> workflow_validation.validate      deterministic, independent of the model
```

`workflow_generator` depends on `agentflow_llm`, `workflow_schema` and `workflow_validation`, and
must not import `app` or `worker` (import-linter contract). It has no database, executor or
credentials: it only holds an `LLMProvider`.

## Trust model

User text and model output are both untrusted.

| Threat                                | Control                                                                                                                                                                                             |
| ------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Model invents node types or tools     | `ModelNode.type` is a `Literal` of the registered types; unknown fields (`tool`, `tools`...) are forbidden                                                                                          |
| Model output claims permissions/roles | `ModelOutput` forbids unknown keys, so `permissions`, `role`, `organization_id`, `execute`, ... reject                                                                                              |
| Model picks credentials or models     | `connection_id` and `model` in a node config reject; people choose them later                                                                                                                       |
| Malformed or oversized output         | strict pydantic schema, node/edge/warning caps; any failure is `InvalidModelOutputError`, nothing used                                                                                              |
| Prompt injection in the description   | constant system prompt; text only in the user message inside `<user_request>` tags it cannot close; the delimiter tags are removed repeatedly and case-insensitively, so they cannot be reassembled |
| Model vouches for its own graph       | the validation report is computed by ADR-007 from the assembled graph, never read from the model                                                                                                    |
| Auto-execution                        | the generator and endpoint have no execution path; the response is data only                                                                                                                        |
| Authorization                         | the endpoint requires the `workflow:write` permission (Editor and above) from the membership row; checked before the provider configuration is revealed                                             |

Prompt injection cannot be "detected"; it is contained: whatever the model says, only schema-valid
proposals over registered types come out, and a proposal has no effect until a person saves it.

The completion request is capped at `MAX_COMPLETION_TOKENS` (4096). The unsupported-integration backstop matches whole words only and skips an integration when the organization has a granted tool in that namespace (`email.search` covers "email") or a granted tool listed in `registry.TOOL_INTEGRATIONS` (`mailbox.read` covers Gmail and email, ADR-033).

## Node allow-list (ADR-005, ADR-034)

`registry.NODE_SPECS` / `NodeTypeName`: `trigger.manual`, `trigger.schedule`, `trigger.webhook`, `action.http`, `action.tool`, `action.transform`, `approval.human`, `condition.branch`, `agent.llm`, `agent.run`, `control.join`, `output`. `control.for_each` is **not** on the list (its nested body graph is not proposed; ADR-034 "Known limitations"). Every config passes `rules.check_config`: the node type's config model, no `connection_id` or `model`, and the checks below.

## Tools (ADR-012)

`action.tool` is offered only when the organization has enabled at least one tool: the prompt lists exactly the enabled tools (name, description, argument properties), and a proposal naming any other tool is rejected as invalid model output. Literal arguments are checked against the tool's JSON input schema (`workflow_validation.tool_argument_errors`; References and `{"expr"}` values are resolved at run time). `connection_id` stays forbidden: people choose credentials, so a proposal that needs a mailbox carries a "select a connection" warning (kind `assumption`) and reports `MISSING_CREDENTIALS` until one is selected.

## Agents (ADR-020, ADR-034)

`agent.run` is offered only when the organization has a published Agent Version of an active Agent. The API (`app/services/generation.assistant_context`) lists the latest version of each active Agent (at most 50) plus versions already on the canvas that still belong to an active Agent here; the list (version id, name, description) goes to the model in an `<untrusted source="bundle" id="published_agents">` block in the user message, because names and descriptions are written by members. Any other id (another organization, archived, older unlisted version, made up) is rejected in code. `evaluator` may not be set by the model.

## Chat builder and field fill (ADR-034)

- `WorkflowGenerator.generate(description, history=..., current_graph=...)`: earlier turns go into `<untrusted source="message" id="history-N-role">` blocks and the canvas into `<untrusted source="bundle" id="current_graph">` (shown whole up to 60,000 characters). The system prompt does not change with them. With a canvas the proposal is a full revised graph; `revision.keep_unchanged_ids` gives a node with a new id but the same type, label and config as exactly one unclaimed canvas node its old id back (edges and References follow), and nodes whose id is on the canvas keep their canvas position. The response adds `reply` (the model's line, or a plain one written in code).
- `FieldFiller.suggest(node_type, node_id, instruction, current_config, graph)` (`field_fill.py`): one node's config. The same `check_config`, plus every `{{ ... }}` Reference must be a pure path naming a node upstream of `node_id` (or `payload`); `connection_id`, `model` and `evaluator` are kept from the current config, never taken from the model. Invalid requests raise `InvalidFieldFillRequestError` before the model is called.

## Output

`WorkflowProposal`: `graph` (ADR-005 definition mapping), `explanations` (`node_id`, one sentence
each), `warnings` (`unsupported_integration`, `unsupported_operation`, `assumption`),
`clarification_questions`, `validation` (`ValidationReport`), `reply` (ADR-034). The graph is a mapping, not a
`WorkflowGraph`, so a graph with a cycle or missing trigger is still returned with its report.

Assembled by the generator, never by the model: node category, ports (the canonical contract of `workflow_schema.ports`), execution
defaults, edge ids (`edge-N`) and layout (columns by longest path, 280 x 140 grid).

Warnings come from the model, plus a deterministic backstop that matches a small keyword list
(`registry.UNSUPPORTED_INTEGRATIONS`: email, Gmail, Slack, Sheets, Salesforce, SMS, databases...)
so a silent model still produces the warning. It never adds nodes.

## HTTP

`POST /organizations/{organization_id}/workflows/generate` with `{"description": "..."}` (1..4000
characters after trimming), optionally `history` (at most 20 `{role: user|assistant, content}`,
each at most 4000 characters) and `current_graph` (the canvas as a mapping, at most 100 nodes and
300 edges; it may be half-filled, so it is not parsed as a `WorkflowGraph`).

`POST /organizations/{organization_id}/workflows/suggest-config` with `{node_type, node_id,
instruction (1..2000), current_config, graph}` returns `{config, explanation, warnings}`.

Both: Editor and above, the `generation` rate-limit bucket, the organization's default provider.

| Status | Meaning                                                                                                       |
| ------ | ------------------------------------------------------------------------------------------------------------- |
| 200    | proposal / suggestion                                                                                         |
| 401    | not authenticated                                                                                             |
| 403    | viewer                                                                                                        |
| 404    | not a member of that organization (also unknown organization)                                                 |
| 422    | invalid request; for suggest-config also an unusable model answer (`code: SUGGESTION_INVALID`, plain message) |
| 429    | rate limited                                                                                                  |
| 502    | generate only: model output unusable (fixed message, no model text echoed)                                    |
| 503    | `code: PROVIDER_NOT_CONFIGURED` (no provider) or `PROVIDER_UNAVAILABLE` (unreachable)                         |

## Evaluation

`workflow_generator.evaluation`: 36 fixed cases (20 plain, 5 ambiguous, 6 unsupported
integrations, 3 adversarial/malformed, 2 deliberately "imperfect" mocked models). Each case has
hand-written expectations and a scripted mock response. Scores: `schema_validity`,
`trigger_correctness`, `node_correctness` (multiset of types), `edge_correctness` (type pairs with
branch handle), `ambiguity_detection`, `unsupported_rejection`.

- CI (deterministic, mocked): `uv run pytest packages/workflow-generator/tests`; print scores with
  `uv run python -m workflow_generator.evaluation`.
- Opt-in real model (not CI, costs money, needs `AGENTFLOW_OPENAI_API_KEY`):
  `uv run python packages/workflow-generator/scripts/evaluate_real_model.py`. It sends the
  requests, not the scripted answers, and skips the mock-only adversarial cases.

The mocked scores validate the pipeline and scorer, not model quality.
