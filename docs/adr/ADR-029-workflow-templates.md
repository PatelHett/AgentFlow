# ADR-029: Workflow templates

- **Status:** Proposed (not implemented)
- **Phase:** 7 – Agent Platform
- **Priority:** Medium
- **Depends on:** ADR-004, ADR-005, ADR-007, ADR-012, ADR-019, ADR-020, ADR-030
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

> **Ordering note.** ADR-030 (export and import) is built BEFORE ADR-029, because Templates reuse its Bundle format. This does not change the approved group sequence.

## Decision

A Template is a prebuilt Workflow, with its Agents, that an organization can clone. Built-in Templates ship in the repository as versioned JSON in the Bundle format (ADR-030). Organization-private Templates are saved from a Workflow. Cloning copies the Workflow and its Agent Versions into the cloner's organization as NEW objects and NEVER references another organization's Agents, Connections or memory. Connections are left unbound. The Tools a Template needs and the Grants the organization holds are checked and reported at clone time. There is no cross-organization sharing and no marketplace in v1. An update to a built-in Template never changes an existing clone. Roles follow ADR-004: Editor and above clone; Admin and Owner publish organization Templates.

## Context

A new organization starts with an empty editor. The roadmap examples (summarise unread Messages, a daily news digest) need Agents, Tools and Connections that are tedious to assemble. ADR-019 already says built-in Agent Presets (Summarizer, Filter) are "copied into the organization ... ADR-029 rules for cloning apply; never shared live". Verified in the code at the base commit: Workflows and Agents are organization-owned rows with composite foreign keys to `organization_id`; a Workflow belongs to a Project with a name unique per Project; every save is an immutable Workflow Version created by `WorkflowVersionService.create` (Editor and above); `agent_definitions` exist but are not yet used by any Node (ADR-020 versions them). The permissions matrix has only read and write for Workflows; "publish" for Templates is new (Proposed details).

## Alternatives considered

- Templates referenced live (an update changes every user): rejected; it breaks the immutability and reproducibility of Workflow Versions and Agent Versions.
- Share Templates between organizations or a marketplace: rejected for v1; it needs moderation, trust and signing (ADR-030 has no signing). Untrusted foreign prompts are exactly the risk.
- Copy Connections with a Template: rejected; Connections are an organization's authorized link to an account.
- Store built-in Templates in the database: rejected; they are code-reviewed product content and belong in the repository with versions.
- A new format for Templates: rejected; the Bundle is already defined and validated (ADR-030).
- Silently fail the clone when a Tool is not Granted: rejected; the user must see what is missing.

## Consequences

- + Fast start; consistent best-practice prompts.
- + Isolation by construction: a clone is a fresh copy.
- - Clones do not receive fixes to the built-in Template; users re-clone to get them (deliberate).
- - Built-in Templates must be maintained and tested against the node catalog and Tools.

## Scope (requirements)

### Built-in Templates

- Stored in the repository as JSON files, one per Template version, e.g. `templates/<slug>/<template_version>.json` (location in Proposed details). Each file is an envelope: `{"template": {"slug", "template_version", "title", "description", "requires": {"tools": [], "connections": []}, "needs_adrs": []}, "bundle": { <ADR-030 Bundle> }}`.
- The `bundle` is exactly the ADR-030 Bundle (same schema, integrity hash, limits, no `connection_id`, no secrets, no memory, no organization ids). It must pass the ADR-030 import validation in CI, so a broken Template fails the build.
- `template_version` is a positive integer; a changed Template gets a new version file; old versions are kept so clones can be traced.
- Built-in prompts are authored by the product team and reviewed in pull requests; they are still marked as `source: built-in` on the Agent copy. They do not carry the "imported, review before running" flag (that flag is for foreign Bundles).

First set of built-in Templates:

| Template | Graph | Needs |
| --- | --- | --- |
| Unread Message Summary | `trigger.manual` -> `mailbox.read` (unread N, default 5) -> Summarizer Agent -> `output` | ADR-019 (`mailbox.read`, `agent.run`, `output`), ADR-020 (Agents); a Mailbox Connection |
| Daily Tech News | `trigger.schedule` (daily) -> `web.search` -> Filter Agent -> Summarizer Agent -> `output` | ADR-019, ADR-020, ADR-021 (`web.search`) |
| Daily Mailbox Digest | `trigger.schedule` (daily) -> `mailbox.read` (unread N) -> Summarizer Agent -> `output` | ADR-019, ADR-020; a Mailbox Connection |
| Web Page Summary | `trigger.manual` (URL input) -> `web.fetch` -> Summarizer Agent -> `output` | ADR-019, ADR-020, ADR-022 (`web.fetch`) |
| Approved HTTP Request | `trigger.manual` -> `action.http` -> `action.transform` -> `approval.human` | Nothing new: only ADR-005 node types and ADR-014 Approvals |

Dependency note: Unread Message Summary and Daily Mailbox Digest cannot ship until ADR-019 and ADR-020 are built (they also need the ADR-013 Mailbox connector); Daily Tech News additionally needs ADR-021; Web Page Summary additionally needs ADR-022. A Template whose dependencies are not built is not listed. ADR-023 (local provider) is not required; Agent model settings in built-in Templates name the default provider. A `trigger.schedule` Node in a Template creates no Schedule; the person creates it (ADR-015).

### Organization-private Templates

- Created from a specific Workflow Version of the organization: the Workflow definition plus the Agent Versions its `agent.run` Nodes reference, serialized as an ADR-030 Bundle (so all ADR-030 exclusions apply: no Connection ids, secrets, memory or organization ids).
- Stored as an immutable row scoped by `organization_id` (table in Proposed details), with name, description, source Workflow Version id, creator and time. Editing a Template means saving a new one.
- Visible only inside the organization. Admin and Owner publish (make visible to the organization's Editors) and unpublish. Unpublishing hides it from the list; existing clones are unaffected. Deleting a Template never deletes clones.

### Cloning

Clone is one transaction that creates NEW objects owned by the cloner's organization:

1. Authorize: Editor or above in the organization (`workflow:write`); choose a target Project.
2. Load the Template. For a built-in Template read the file (integrity hash checked); for an organization Template load by id within the caller's organization (another organization's Template is a 404).
3. Run the ADR-030 pipeline steps 4 to 7 on the Bundle (schema, limits, integrity, validation with the cloner's context). A failure stops the clone.
4. Create a NEW Workflow, NEW Agents (one per Bundle Agent) each with a NEW Agent Version 1 holding a copy of the configuration, and a first Workflow Version whose `agent.run` Nodes reference the new Agent Versions. No id from the Template, from the source organization or from another clone is reused.
5. Leave every Connection unbound (`connection_id` null).
6. Compute and return the clone report (below).
7. Record the origin (Template slug and version, or Template id) on the new Workflow and an audit entry.

A clone never references another organization's Agents, Connections or memory, and never copies Persistent Memory. After cloning, the objects are ordinary: edits never flow back to the Template and Template updates never flow to the clone.

### Clone report (checked at clone time)

- Required Tools: each Tool the Workflow or its Agents use, whether it is registered, and whether the organization holds a Grant (ADR-012).
- Required Connections: each Node that needs one, shown as unbound.
- A Tool that is not Granted does not block the clone; it is reported with "ask an Admin or Owner to Grant it", and the Workflow shows `MISSING_PERMISSION` until then. A Tool that is not registered blocks the clone (`UNKNOWN_TOOL`).
- Warnings from the ADR-007 validator are returned unchanged.

### Roles (ADR-004)

Viewer: browse Templates. Editor and above: clone. Admin and Owner: create and publish, unpublish and delete organization Templates. Built-in Templates are read-only for everyone.

## Validation rules

- A built-in Template file must pass the ADR-030 Bundle validation in CI: strict schema, integrity hash, at most 100 Nodes and 20 Agents, no unknown Tools, no `connection_id`, no secrets.
- Template envelope: `slug` matches `^[a-z][a-z0-9-]{0,63}$` and is unique; `template_version` is an integer at least 1 and unique per slug; `needs_adrs` lists only existing ADR numbers.
- Organization Template: name 1-200 characters unique per organization; description at most 2,000; the source Workflow Version belongs to the same organization; every referenced Agent Version belongs to the same organization.
- Clone: ADR-030 validation rules apply to the Bundle with the cloner's context; the target Project belongs to the cloner's organization; an `agent.run` reference may only resolve to an Agent Version created by this clone.
- Name collisions in the Project are resolved by suffixing, not by overwriting.

## Limits

- Bundle limits of ADR-030 apply: 1 MiB, 100 Nodes, 20 Agents.
- Organization Templates: 50 per organization (Proposed details).
- Clones per organization: 30 per hour (Proposed details).
- Built-in Templates in the first release: 5 (about 5 files, each at most 256 KiB, Proposed details).
- Template list page size: 25.

## Failure cases

| Situation | Typed error | State afterwards | What the user sees |
| --- | --- | --- | --- |
| Template not found or in another organization | HTTP 404 `template_not_found` | Nothing written | Not found (never revealing that it exists elsewhere) |
| Caller is a Viewer | HTTP 403 | Nothing written | Insufficient role |
| Non-Admin tries to publish an organization Template | HTTP 403 | Nothing written | Only Admin or Owner can publish |
| Template file fails validation or hash | HTTP 500 `template_corrupt` (and CI fails before release) | Nothing written | "This Template is unavailable"; details in the log |
| Template needs a Tool that is not registered | HTTP 422 `clone_validation_failed` (`UNKNOWN_TOOL`) | Nothing written | Tool name and the ADR it needs |
| Tool registered but not Granted | Not an error; `tool_not_granted` item in the clone report | Clone succeeds; Workflow shows `MISSING_PERMISSION` | Which Tool; ask an Admin or Owner |
| Connection needed | Not an error; `connection_unbound` item | Clone succeeds; Nodes unbound | Which Node; bind a Connection |
| Target Project in another organization | HTTP 404 | Nothing written | Not found |
| Clone limit exceeded | HTTP 429 `clone_rate_limited` | Nothing written | Retry time |
| Clone fails mid-way (database error) | HTTP 500 | Transaction rolled back; no partial Workflow or Agents | Generic error |
| Saving a Template from a Workflow with a detectable secret | HTTP 422 `template_contains_secret` | Nothing written | Field path, never the value |
| Organization Template limit reached | HTTP 409 `template_limit_reached` | Nothing written | Limit and a hint to delete one |
| Built-in Template updated after cloning | Not an error | Existing clones unchanged | Clone shows its origin version; "a newer version exists" notice only |

Failure reasons are redacted (ADR-016) before storage.

## Security considerations

- Isolation: a clone is built only from the Template's Bundle. It never contains, reads or references another organization's Agents, Agent Versions, Connections, Grants or memory. All rows are created with the cloner's `organization_id`; ids inside a Bundle are never used as keys.
- Organization Templates are stored through the ADR-030 Bundle path, so no Connection id, secret, memory or organization id can enter them.
- Template content is not trusted blindly: clones go through the same strict validation as imports. Built-in Templates come from reviewed code; organization Templates come from the same organization's members.
- Cloning never widens permissions. Agent Versions copied by a clone are subject to effective-tools intersection with the organization's Grants at every call (ADR-020); a Template cannot grant a Tool.
- Sensitive Tools: a Template's Agents default to Approval mode; Sensitive Tools still need an Approval in either mode (ADR-020). Built-in Templates contain no Sensitive Tool in an Autonomous Agent.
- Cloning executes nothing and creates no Schedule; a person starts and schedules it.
- Prompts in built-in Templates are labelled Untrusted-Content-aware (they tell the model that Message and web content is data); they do not replace the platform's own ADR-031 delimiting.
- No sharing between organizations in v1, so there is no path for one organization to plant prompts in another.
- Audit: create, publish, unpublish, delete and clone are logged with actor, organization, Template and version.
- Updates never reach clones, so a compromised later Template version cannot silently change a running Workflow.

## Related ADRs

ADR-003 (scoping), ADR-004 (roles), ADR-005 (Workflow Versions), ADR-007 (validator), ADR-012 (Tools, Grants), ADR-013 (Mailbox connector), ADR-015 (schedules), ADR-019 (`mailbox.read`, `agent.run`, `output`, Agent Presets), ADR-020 (Agent Versions), ADR-021 (`web.search`), ADR-022 (`web.fetch`), ADR-023 (provider choice, not required), ADR-030 (Bundle format, built first), ADR-031 (Untrusted Content).

## Acceptance tests

- [ ] Every built-in Template file passes the ADR-030 import validation in CI (schema, hash, limits, no unknown Tools).
- [ ] Cloning creates a NEW Workflow, NEW Agents and NEW Agent Versions in the cloner's organization; no id equals one in the Template or another organization.
- [ ] A clone never references another organization's Agents, Connections or memory (cross-organization fixture test).
- [ ] After cloning, all Connections are unbound.
- [ ] The clone report lists required Tools and which Grants are missing; a missing Grant does not block the clone, an unknown Tool does.
- [ ] Updating a built-in Template (new `template_version`) does not change an existing clone.
- [ ] Viewer cannot clone; Editor can; only Admin or Owner can publish or unpublish an organization Template.
- [ ] Another organization's Template is a 404.
- [ ] Saving a Template from a Workflow strips Connection ids and fails on a detectable secret.
- [ ] Unpublishing or deleting an organization Template leaves existing clones intact.
- [ ] A failing clone leaves no partial objects.
- [ ] Cloning creates no Schedule and runs nothing.
- [ ] Templates whose dependencies (ADR-019 to ADR-022) are not built are not listed.
- [ ] Clone and Template actions appear in the audit log.

## Proposed details (not yet reviewed)

- Repository location and file naming for built-in Templates, and the envelope fields (`slug`, `template_version`, `requires`, `needs_adrs`).
- The rest of the first set beyond the two roadmap examples: Daily Mailbox Digest, Web Page Summary and Approved HTTP Request.
- Clone creates each Agent with Agent Version 1 directly, without the publish-time Grant check (an ungranted Tool is reported instead); the effective-tools check still applies at run time. Alternative: clone Agents as Drafts and require publish, which would make clones unusable until reviewed even though built-in prompts are already reviewed. For organization Templates saved by the same organization this is also acceptable, since its members authored them; a Template imported from a foreign Bundle is not a Template until an Admin saves it from a reviewed Workflow.
- The Agent copy keeps a `source` field (`built-in` or `template:<id>`); the schema location of that field.
- Table for organization Templates (`workflow_templates`: id, organization_id, name, description, bundle JSONB, source workflow version id, created_by_id, published_at, created_at; immutable apart from publish state) and the meaning of "publish" as a visibility flag.
- Only Admin and Owner can create (not only publish) organization Templates; Editors cannot draft one.
- Numeric limits: 50 organization Templates, 30 clones per hour, 256 KiB per built-in file, list page size 25.
- Error names (`template_not_found`, `template_corrupt`, `clone_validation_failed`, `clone_rate_limited`, `template_contains_secret`, `template_limit_reached`) and report item names (`tool_not_granted`, `connection_unbound`).
- The "newer version exists" notice on a clone.
- Template Agents' default provider and model names.
- Origin recorded on the Workflow as audit and description metadata, not in the immutable definition.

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
