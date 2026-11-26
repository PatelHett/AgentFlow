# Workflow export, import and Templates (ADR-030, ADR-029)

A **Bundle** is one JSON document: a Workflow definition, the Agent Versions it uses (configuration only), the names of the Tools it needs and a SHA-256 integrity hash. Export writes one, import reads one, and a Template is a Bundle plus a little metadata. Details and decisions are in [ADR-030](../adr/ADR-030-workflow-export-and-import.md) and [ADR-029](../adr/ADR-029-workflow-templates.md).

## Bundle (`bundle_schema_version` "1.0")

```
{ bundle_schema_version, workflow: {name, description, definition}, agents: [{key, name, description, config}],
  tools: [sorted tool names], integrity: {algorithm: "sha256", hash} }
```

- `definition` is an ADR-005 graph in which an `agent.run` Node names its Agent by `config.agent_key` (a key from `agents[].key`), never by `agent_version_id`.
- Never present: Connection ids (`connection_id` is null), secrets, memory, organization, project, workflow, user or Agent ids, `private_egress_override`.
- Hash: SHA-256 of the UTF-8 canonical form of the Bundle without `integrity` (`json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False)`). It detects damage, **not forgery**: anyone can recompute it, there is no signing, and the UI never calls a matching hash "verified".

## Code map (`apps/api/app`)

| File                                 | Role                                                                                                                  |
| ------------------------------------ | --------------------------------------------------------------------------------------------------------------------- |
| `schemas/bundles.py`                 | strict Bundle models, import, clone and Template DTOs                                                                 |
| `services/bundle_format.py`          | pure: size, depth, strict JSON, limits, canonical form and hash, secret patterns, Connection stripping, `BundleError` |
| `services/bundle_check.py`           | `BundleChecker`: import pipeline steps 4 to 7, shared with cloning                                                    |
| `services/bundles.py`                | `BundleExporter`, `build_bundle`, `BundleService` (export, import, finish)                                            |
| `services/template_catalog.py`       | built-in Template files, listing rule, `seal` command                                                                 |
| `services/templates.py`              | organization Templates, clone, origin                                                                                 |
| `repositories/bundles.py`            | import records, Template rows, name sets, hourly counts                                                               |
| `api/bundles.py`, `api/templates.py` | routes                                                                                                                |
| `builtin_templates/<slug>/<n>.json`  | the five built-in Templates (envelope + Bundle)                                                                       |

## Import pipeline (nothing is written before step 8; nothing is ever executed)

1. Authorize (Editor+). 2. Size (1 MiB, `bundle_too_large`). 3. Strict JSON (duplicate keys, NaN, Infinity, depth 32: `bundle_malformed`). 4. Schema, unknown fields forbidden, version known (`bundle_schema_invalid`, `bundle_version_unsupported`). 5. Limits: 100 Nodes, 400 edges, 20 Agents, 64 KiB per string (`bundle_limit_exceeded`). 6. Integrity (`bundle_integrity_mismatch`). 7. Semantic: Agent rules (ADR-020 Draft rules, registered Tools), declared `tools` equal to derived, Connection ids dropped with `CONNECTION_REFERENCE_REMOVED`, `agent_key` placeholders, `WorkflowGraph`, then the ADR-007 validator with the importer's context. Any error-severity issue blocks (`bundle_validation_failed`) except `MISSING_CREDENTIALS` and `MISSING_PERMISSION`, which are reported as unbound Connections and Tools not Granted. 8. One transaction writes the Workflow (no Version), the Agents as flagged Drafts and the import record. 9. Report.

Error bodies carry codes, paths and counts, never Bundle content. 20 imports per organization per hour.

### Finish import

Workflows have no draft state and a Workflow Version may not reference a Draft Agent, so the first Workflow Version waits: the import record keeps the graph with `agent_key` placeholders. A person reads each imported Agent's prompt and publishes it with `confirm_prompt_reviewed` (the confirmation clears the "imported, review before running" flag; the Playground refuses flagged Agents). `POST /imports/{id}/finish` then rewrites each key to the Agent's newest Version id, re-validates and saves Workflow Version 1 (`agents_not_published` until every Agent has a Version).

## Templates

- **Built-in**: `builtin_templates/<slug>/<template_version>.json`, envelope `{template: {slug, template_version, title, description, requires, needs_adrs}, bundle}`. Listed only when every required Tool is registered. A test imports every shipped file through the real importer, so a broken Template fails CI. After editing one run `python -m app.services.template_catalog seal`, then Prettier.
- **Organization**: table `workflow_templates` (Bundle JSONB, immutable except `published_at`, trigger-enforced); Admin and Owner create, publish, unpublish, delete (50 per organization); drafts are invisible to other roles; another organization's Template is a 404.
- **Clone** (`POST /templates/builtin/{slug}/clone`, `POST /templates/{id}/clone`, Editor+): checks as import steps 4 to 7, then one transaction creates new Agents each with Agent Version 1, a new Workflow and Workflow Version 1; Connections unbound; origin stored in `workflows.origin`; the report lists required Tools (registered, granted) and `tool_not_granted` / `connection_unbound` items. An unregistered Tool blocks (`clone_validation_failed`); an ungranted one does not. 30 clones per organization per hour. A new built-in version never changes an existing clone; `GET /workflows/{id}/template-origin` says whether a newer one exists.

## Permissions

| Permission         | Roles                      |
| ------------------ | -------------------------- |
| `workflow:export`  | Editor, Admin, Owner       |
| `templates:read`   | every role                 |
| `templates:manage` | Admin, Owner               |
| import, clone      | `workflow:write` (Editor+) |

## UI (`apps/web`)

`features/bundles` (`ExportButton` on the Workflows page, `ImportScreen` at `/import`), `features/templates` (`TemplateGallery` at `/templates`), and the imported-Agent banner and confirmation in `features/agents/AgentScreen.tsx`. Playwright: `e2e/templates.spec.ts`.

## Wave-2 additions (ADR-024, 025, 026, 027)

- Agent Versions named inside a For-Each body, and an `agent.run` Node's Evaluator, are exported as bundle-local `agent_key`s like the main Agent (never an organization id) and rewritten on import. Connection ids inside a For-Each body are removed too.
- Agent limits carry `token_budget` (ADR-025) and `max_tokens` (ADR-027).
- `delegates` (Agent Version ids) are organization-scoped and are not exported; an imported Supervisor has none until a person adds them.
- Memory (entries and the organization setting) is never exported, cloned or imported; `test_memory_excluded_from_bundles.py` checks it.
