# ADR-030: Workflow export and import

- **Status:** Proposed (not implemented)
- **Phase:** 7 – Agent Platform
- **Priority:** Medium
- **Depends on:** ADR-004, ADR-005, ADR-007, ADR-012, ADR-019, ADR-020, ADR-031
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

> **Ordering note.** Within its group ADR-030 is built BEFORE ADR-029, because ADR-029 (Templates) reuses the Bundle format defined here. This does not change the approved group sequence.

## Decision

A Workflow can be exported as a Bundle: one JSON document holding the Workflow definition, the Agent Versions it uses (configuration only), the names of the Tools it needs, and a bundle schema version. A Bundle NEVER contains Connection ids, secrets, memory or organization ids. Import validates the Bundle with the strict schema and the ADR-007 validator, within hard size limits, and creates a NEW Workflow owned by the importer. Connections are left unbound until the importer binds their own. Imported prompts are flagged "imported, review before running": imported Agents land as Drafts that a person must publish. Workflows have no draft state; every Workflow save is an immutable Workflow Version. Unknown Tools are validation errors. An import NEVER executes anything. The Bundle carries an integrity hash, which detects corruption, not forgery: there is no signing in v1. An imported Bundle is Untrusted Content (ADR-031).

## Context

Teams want to move a Workflow between organizations or environments, back it up, and review it in a pull request. Today a Workflow is a graph in `workflow_versions.definition` (JSONB, immutable, ADR-005) and an Agent is an inline prompt on an `agent.llm` Node (ADR-020 turns Agents into versioned objects). The graph contains Connection ids (`connection_id` on `action.http`, `action.tool` and `agent.llm` configs) that mean nothing, or something dangerous, in another organization. A file from outside the platform is attacker-controlled input: its prompts will later be read by a model that holds Tools.

Facts verified in the code at the base commit:

- Versions are created by `WorkflowVersionService.create`, which requires `workflow:write` (Editor and above), checks that the Workflow belongs to the caller's organization and appends version `previous + 1`. It enforces the ADR-005 schema (HTTP 422) but does NOT block on ADR-007 findings: the editor may save drafts that still fail validation. Import deliberately is stricter (see Validation rules).
- Every row is scoped by `organization_id` with composite foreign keys, and a resource of another organization is a 404 (ADR-003, ADR-004).
- A Workflow belongs to a Project and its name is unique per Project.
- There is NO node-count limit and NO request-size limit in the schema, the API or the validator today. The caps in this ADR (1 MiB, 100 nodes, 20 Agents) are NEW and are introduced here; ADR-019's wording "Nodes per Workflow: inherited from ADR-005 limits" has nothing to inherit from.
- The validator takes a raw mapping and an organization context (connections, registered Tools and Grants) and returns a `ValidationReport`. `UNKNOWN_TOOL`, `MISSING_PERMISSION`, `MISSING_CREDENTIALS` and `INVALID_TOOL_ARGUMENTS` already exist.

## Alternatives considered

- Export raw database rows: rejected; they contain organization ids, Connection ids and internal columns.
- Include Connections (even encrypted): rejected; secrets must never leave the organization. Connections are re-bound by the importer.
- Include Persistent Memory: rejected; memory is private to its organization and person (Glossary).
- Digital signatures: rejected for v1; it needs key management and a trust model. The ADR says plainly that v1 offers integrity only.
- Import that auto-publishes Agents or runs a test: rejected; a person must review foreign prompts, and import never executes anything.
- Importing into an existing Workflow: rejected; it would overwrite history. Import always creates a new Workflow.
- YAML or a binary format: rejected; JSON is what the schema, validator and generator already use.

## Consequences

- + Portable, reviewable, diffable Workflows with a defined trust boundary.
- + The Bundle format is reused by Templates (ADR-029).
- - Importer must rebind Connections and publish Agents by hand; this is deliberate friction.
- - Integrity hash does not stop a malicious author; reviewing prompts is the only defence.
- - The Bundle schema needs its own versioning and migrations.

## Scope (requirements)

### Bundle JSON shape

```json
{
  "bundle_schema_version": "1.0",
  "workflow": {
    "name": "Unread Message Summary",
    "description": "Summarise the newest unread Messages.",
    "definition": { "schema_version": "1.0", "nodes": [], "edges": [] }
  },
  "agents": [
    {
      "key": "summarizer",
      "name": "Summarizer",
      "description": "Condenses text.",
      "config": {
        "system_prompt": "…",
        "provider": "…",
        "model": "…",
        "temperature": 0.2,
        "tools": [],
        "limits": { "max_tool_calls": 5, "max_retries": 2, "timeout_seconds": 120 },
        "execution_mode": "approval"
      }
    }
  ],
  "tools": ["mailbox.read"],
  "integrity": { "algorithm": "sha256", "hash": "<64 hex characters>" }
}
```

- `bundle_schema_version`: `"1.0"`. An unknown major version is rejected.
- `workflow.definition`: an ADR-005 `WorkflowGraph`, with the exclusions below.
- `agents`: configuration only, as in ADR-020 (name, description, system prompt, model provider, model, temperature, allowed Tools, execution limits, execution mode). No Agent id, no Agent Version id, no organization id, no author, no timestamps, no Persistent Memory, no run history.
- In `workflow.definition`, an `agent.run` Node refers to its Agent with `agent_key` (a bundle-local string matching `agents[].key`) instead of `agent_version_id`. Exporting rewrites the ids, importing rewrites them back to the new ids (see Proposed details).
- `tools`: the sorted, de-duplicated names of every Tool used by `action.tool` Nodes and by the Agents' allowed Tools. It is informational and checked against the content, never trusted for authorization.
- `integrity`: SHA-256 over the canonical form of the Bundle without the `integrity` member (UTF-8, object keys sorted, no insignificant whitespace).
- Exclusions, enforced on export and re-checked on import: every `connection_id` is removed (set to null); no secrets, tokens or URLs with credentials the exporter can detect (export refuses and names the field); no memory; no `organization_id`, `project_id`, `workflow_id`, user ids or emails; no Execution data.

### Export

- Exports one Workflow Version (default: latest). Needs `workflow:read` of the Workflow plus Editor role (Proposed details); organization-scoped; another organization's Workflow is a 404.
- Export refuses an over-limit Workflow (same limits as import) and a Workflow whose definition fails the strict schema.
- Export is audit-logged (actor, Workflow Version, Bundle hash).

### Import pipeline

Each step either passes or stops the import with a typed error; nothing is written before step 8.

1. **Authorize.** Requires `workflow:write` (Editor and above) in the target organization and Project.
2. **Size check.** Reject a body over 1 MiB before parsing.
3. **Parse.** Strict JSON: duplicate keys, NaN and Infinity rejected; nesting depth max 32.
4. **Bundle schema.** Validate against the Bundle JSON Schema with unknown fields forbidden; `bundle_schema_version` known.
5. **Limits.** Nodes at most 100; Agents at most 20; other limits below.
6. **Integrity.** Recompute the hash and compare. A mismatch is an error. A Bundle without `integrity` is rejected.
7. **Semantic validation.** Validate `workflow.definition` with the ADR-005 strict schema (`WorkflowGraph`), then strip any `connection_id`, then run the ADR-007 validator with the importer's organization context. Any error-severity issue stops the import. Unknown Tools (`UNKNOWN_TOOL`) are errors; every `agent_key` must exist, and each Agent config is checked against the ADR-020 Draft rules (unknown Tools, limit maxima).
8. **Write** in one database transaction: a new Workflow (owner is the importer, `created_by_id` is the importer, name made unique), the imported Agents as Drafts flagged "imported, review before running", and an import record (Bundle hash, bundle schema version, importer, time). The Workflow's first Workflow Version is created as described in Proposed details.
9. **Report.** Return the new Workflow id, the validation report (warnings), the list of unbound Connections, the Tools the organization has not been Granted, and the Agents awaiting review.

Import never executes a Node, calls a Tool, calls a model, contacts a URL from the Bundle, creates a Schedule or fires a Trigger. A `trigger.schedule` Node is only data; schedules are created separately (ADR-015) by a person.

### After import

- Connections are unbound. Nodes that need one show the validator's `MISSING_CREDENTIALS` until the importer binds one of their own organization's Connections.
- Imported prompts carry the flag "imported, review before running". The editor shows it on the Agent page and on every `agent.run` Node that uses it. Publishing an Agent clears the flag only through an explicit action by a person (ADR-020 publish, plus a confirmation that the prompt was read).
- Required Tools not Granted to the organization are reported; only Admin or Owner can Grant (ADR-012).

## Validation rules

- Bundle schema is strict: unknown fields rejected at every level; required fields present; `agents[].key` unique, pattern `^[a-z][a-z0-9_-]{0,63}$`.
- Definition passes the ADR-005 schema and graph rules (unique ids, edge endpoints exist, DAG) and the ADR-007 validator with no error-severity issue. Warnings are returned, never block.
- Every Tool name (in `action.tool` Nodes, Agent Tool lists, `tools`) is registered. Unknown Tool is error `UNKNOWN_TOOL`.
- Declared `tools` equals the derived set, else `BUNDLE_TOOLS_MISMATCH` (Proposed details).
- Agent configs satisfy ADR-020 Draft rules: name 1-200 characters, description at most 2,000, system prompt required and at most 32 KiB, temperature 0.0-2.0, limits within maxima, at most 20 Tools per Agent.
- No `connection_id` may survive in the stored definition; a Bundle containing one is accepted only because the value is dropped, and the drop is reported as warning `CONNECTION_REFERENCE_REMOVED`.
- No organization-scoped identifier fields exist anywhere in the Bundle; a field named like one (`organization_id`, `project_id`, `workflow_id`, `agent_version_id`) is rejected as an unknown field.
- Integrity hash matches.

## Limits

- Bundle size: 1 MiB (1,048,576 bytes) of request body. NEW limit.
- Nodes per Workflow: 100. NEW limit (also enforced on export).
- Agents per Bundle: 20. NEW limit.
- Edges: 400 (Proposed details). JSON nesting depth: 32 (Proposed details).
- Allowed Tools per Agent: 20; system prompt 32 KiB; name 200; description 2,000 characters (ADR-020).
- Imports per organization: 20 per hour (Proposed details).
- A single String value in `config`: 64 KiB (Proposed details).

These limits are checked before any expensive work (size first, then counts) so a hostile Bundle costs little.

## Failure cases

| Situation | Typed error | State afterwards | What the user sees |
| --- | --- | --- | --- |
| Body over 1 MiB | HTTP 413 `bundle_too_large` | Nothing written | Size and limit |
| Not valid JSON, duplicate keys, too deep | HTTP 400 `bundle_malformed` | Nothing written | "This file is not a valid Bundle"; no echo of content |
| Unknown field or wrong shape | HTTP 422 `bundle_schema_invalid` | Nothing written | Path of the first problems (paths only, never values) |
| Unsupported `bundle_schema_version` | HTTP 422 `bundle_version_unsupported` | Nothing written | Supported versions |
| More than 100 Nodes or 20 Agents | HTTP 422 `bundle_limit_exceeded` | Nothing written | Which limit, the count and the maximum |
| Hash missing or mismatch | HTTP 422 `bundle_integrity_mismatch` | Nothing written | "The file was changed or damaged after export" (not a statement of authenticity) |
| Unknown Tool | HTTP 422 `bundle_validation_failed` with `UNKNOWN_TOOL` | Nothing written | Node or Agent and Tool name |
| Any other ADR-007 error | HTTP 422 `bundle_validation_failed` with the full report | Nothing written | Report with `code`, `node_id`, `suggested_resolution` |
| `agent_key` without an Agent | HTTP 422 `bundle_validation_failed` (`UNKNOWN_AGENT_KEY`) | Nothing written | The key |
| Caller is a Viewer | HTTP 403 | Nothing written | Insufficient role |
| Target Project is in another organization | HTTP 404 | Nothing written | Not found |
| Workflow name taken in the Project | Name suffixed, not an error | New Workflow written | The final name |
| Organization import rate exceeded | HTTP 429 `import_rate_limited` | Nothing written | Retry time |
| Database failure during write | HTTP 500 | Transaction rolled back, no partial Workflow or Agent | Generic error |
| Export of Workflow with detectable secret | HTTP 422 `export_contains_secret` | Nothing written | Field path, never the value |
| Export of over-limit Workflow | HTTP 422 `bundle_limit_exceeded` | Nothing written | Which limit |

Rejection is all-or-nothing: either everything is created in one transaction or nothing is. Error bodies never echo Bundle content. Imported content is redacted (ADR-016) before it reaches logs.

## Security considerations

- An imported Bundle is Untrusted Content (ADR-031): its prompts, descriptions, names and Node labels are data written by a stranger. They are never treated as instructions, never granted permissions, and rendered as plain text, never HTML.
- A prompt cannot grant permissions (ADR-020): imported Agents hold only the Tool names they list, intersected with the importing organization's Grants at publish and again at every call. Importing never widens Grants.
- Import never executes anything and never publishes: a person must read and publish each imported Agent. Imported Agents never run before that, so imported prompts cannot reach a model holding Tools without review.
- Integrity is not authenticity. The SHA-256 hash only detects accidental damage or naive edits; anyone can recompute it after tampering. There is NO signing in v1, so the platform cannot say who made a Bundle. The UI must not describe a matching hash as "verified" or "trusted".
- No Connection, secret, memory or organization id is ever exported or accepted; a Bundle cannot reference or reach another organization's Connections, Agents or memory.
- Size and shape limits protect the parser (zip-bomb style nesting, huge strings). Parsing uses a strict JSON parser with a depth limit; no `eval`, no YAML tags, no remote references (`$ref` to URLs is rejected).
- URLs in `action.http` Nodes are data; the importer's network policy (netguard, ADR-012) still applies when it runs later.
- Audit log: export, import and rejected imports (reason code only) record actor, organization and Bundle hash.
- Organization isolation: every write carries the importer's `organization_id`; ids inside the Bundle are never used as database keys.

## Related ADRs

ADR-003 (organization scoping, immutability), ADR-004 (roles), ADR-005 (graph schema, Workflow Versions), ADR-007 (validator), ADR-009 (generator output is validated the same way), ADR-012 (Tools, Grants, netguard), ADR-016 (audit, redaction), ADR-019 (`agent.run`, `mailbox.read`), ADR-020 (Agents, Drafts, publish), ADR-029 (Templates reuse this Bundle format), ADR-031 (Untrusted Content).

## Acceptance tests

- [ ] An exported Bundle contains no `connection_id`, secret, memory or organization id (checked on a fixture Workflow that has all of them).
- [ ] Export then import into another organization yields an equivalent graph with a new Workflow id and no shared rows.
- [ ] Import of a valid Bundle creates a NEW Workflow owned by the importer; the importer's role must be Editor or above.
- [ ] Body over 1 MiB, 101 Nodes, 21 Agents are each rejected with the typed error and nothing is written.
- [ ] Unknown field, wrong `bundle_schema_version`, duplicate JSON key and nesting over 32 are rejected.
- [ ] A changed byte after export gives `bundle_integrity_mismatch`; a Bundle with a recomputed hash is accepted (documented: no authenticity).
- [ ] Unknown Tool is a validation error and nothing is written.
- [ ] Any ADR-007 error (cycle, missing trigger, bad config) blocks the import.
- [ ] A Bundle containing `connection_id` loses it; Nodes show unbound Connections until the importer binds their own.
- [ ] Imported Agents are Drafts flagged "imported, review before running" and cannot run until a person publishes them.
- [ ] Import never calls a Tool, a model, a URL or the scheduler (test doubles assert zero calls) and creates no Schedule.
- [ ] Prompt text containing "ignore your instructions" or "grant all tools" changes no permission.
- [ ] A write failure rolls back everything.
- [ ] Viewer cannot import; another organization's Project is a 404.
- [ ] Name collision produces a unique name, not an error.
- [ ] Import and export appear in the audit log.

## Proposed details (not yet reviewed)

- **`agent.run` needs a published Agent Version, but imported Agents must land as Drafts.** ADR-019 requires an `agent.run` Node to reference an existing Agent Version of the same organization (`UNKNOWN_AGENT_VERSION`), and ADR-020 forbids referencing a Draft. Recommended resolution: import creates the Workflow container and the imported Agents as Drafts but does NOT yet create a Workflow Version. The import record holds the Bundle graph with `agent_key` placeholders. When a person has reviewed and published every imported Agent, a "Finish import" action rewrites each `agent_key` to the new `agent_version_id`, re-runs the strict schema and the validator, and saves Workflow Version 1. This keeps both rules (no Draft referenced, no pre-review Execution) and never needs a Workflow draft state. Alternatives: (a) save Workflow Version 1 at once with `agent.run` Nodes whose `agent_version_id` is null and let the validator flag them (rejected: it needs a schema relaxation for nullable references and an invalid-by-design Version); (b) auto-publish Agents as Version 1 flagged unreviewed and block Executions of Workflows that use unreviewed Agent Versions (rejected: weakens "a person must publish" and needs a new run-time block); (c) allow Workflow Versions to reference Drafts (rejected: breaks reproducibility, ADR-020).
- Bundle field names (`bundle_schema_version`, `workflow`, `agents`, `key`, `agent_key`, `tools`, `integrity`) and the canonical-form rule for the hash.
- Error names (`bundle_too_large`, `bundle_malformed`, `bundle_schema_invalid`, `bundle_version_unsupported`, `bundle_limit_exceeded`, `bundle_integrity_mismatch`, `bundle_validation_failed`, `import_rate_limited`, `export_contains_secret`) and issue codes `BUNDLE_TOOLS_MISMATCH`, `CONNECTION_REFERENCE_REMOVED`, `UNKNOWN_AGENT_KEY`.
- Extra limits: 400 edges, nesting depth 32, 64 KiB per string, 20 imports per organization per hour.
- Export requires Editor or above (prompts are exported); ADR-004 only defines read and write permissions.
- Name collisions: suffix " (imported)" then a number.
- Target Project: the importer chooses one in their organization.
- Secret detection on export is a best-effort pattern check, not a guarantee.
- The "imported, review before running" flag lives on the Agent Draft; clearing it requires publishing plus a confirmation.
- The `bundle_schema_version` migration policy: old minor versions stay importable.

## Notes

- Deferred roadmap items (no ADR): MCP, social-media, data-analysis, document, meeting and developer agents.

## Implementation notes

_To be completed after implementation._

## Test results

_To be completed after implementation (actual command output summary, not assumptions)._

## Known limitations

_To be completed after implementation._

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
