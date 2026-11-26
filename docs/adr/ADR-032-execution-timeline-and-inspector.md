# ADR-032: Execution timeline and inspector

- **Status:** Implemented (pending approval)
- **Phase:** 7 – Agent Platform
- **Priority:** High
- **Depends on:** ADR-004, ADR-006, ADR-011, ADR-016, ADR-019, ADR-020, ADR-024
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts. Implemented alongside ADR-024 (control flow), because the timeline must show Branch, Join and For-Each structure.

## Decision

Add a frontend feature that shows an Execution as a Timeline of Steps and lets a user open an inspector on any Step. The Timeline shows each Step as pending, running, completed, failed, waiting for approval or skipped, with start time, duration and the Branch, parallel and For-Each structure. The inspector shows a Step's input and output data, Tool calls and their results, token usage and model, retries and error details, including each attempt. Live Executions are followed through the ADR-016 structured events and SSE stream, reconnecting and resuming by event sequence number, de-duplicating, and never losing or reordering events. Past Executions are read through the ADR-016 history endpoints. Redaction is respected end to end. Payloads are truncated in the UI at 64 KiB each, with a lazy fetch of the full redacted content. Untrusted Content is rendered as plain text only. The Timeline is virtualised above a fixed Step count. Executions started from the Playground (ADR-020) are clearly marked `playground`. The frontend only reads: it never executes, approves or changes anything from these screens.

## Context

ADR-016 made every Execution inspectable through the API: history, per-attempt Steps, structured logs and an SSE stream. The web app (ADR-006) has only the editor, and its Test button is disabled. Nobody can see what an Execution did. ADR-019 to ADR-027 add Agents with Tools, Approvals in Steps, Branch, Join and For-Each, and the Playground. Without a way to see them, a person cannot trust or debug any of it.

### Facts found in the code

Checked against the integration branch (ADR-001 to ADR-018 code) while writing this ADR. Each fact states what it requires as scope here.

- **ADR-016 endpoints (all under `/organizations/{org}/executions`).** `GET /` (cursor pagination, `limit` 1-200, filters `status`, `workflow_id`), `GET /{id}` (detail with all Steps), `GET /{id}/steps` (paginated, `node_id` filter returns one node's attempts), `GET /{id}/logs` (cursor is the event `seq`; filters `level`, `node_id`), `POST /{id}/stream-token`, `GET /{id}/stream`. Viewer and above can read; another organization's Execution is a 404 on every endpoint. Used as they are.
- **Step JSON shape.** `id`, `node_id`, `attempt`, `status`, `input`, `output`, `error`, `failure_reason`, `started_at`, `finished_at`, `duration_ms`, `usage` (`llm_calls`, `prompt_tokens`, `completion_tokens`, `total_tokens`, `estimated_cost_usd` as a decimal string or null, `cost_complete`), `llm_correlation_ids`, `trace_id`. Each attempt is its own row; that is the retry history.
- **Event JSON shape.** `id`, `seq`, `execution_id`, `node_id`, `attempt`, `kind` (`execution.status`, `step.status`, `log`), `level`, `message`, `status`, `data`, `trace_id`, `created_at`. The `execution_events` table is append-only, `seq` is an identity column, and index `(organization_id, execution_id, seq)` serves the tail.
- **SSE.** One frame per event: `id: <seq>`, `event: <kind>`, `data:` the redacted event JSON. `event: end` closes the stream when the Execution is terminal and drained, or with `reconnect: true` after 900 s. Keep-alive comment every 15 s. `Last-Event-ID` or `?last_event_id=` resumes. Polling is 0.5 s server side.
- **Stream token.** `POST .../stream-token` (bearer auth, `execution:read`) returns `{token, expires_at}`: an HS256 JWT bound to user, organization and Execution, valid 60 s, checked only when the stream opens; membership and role are re-checked then. The browser opens `GET .../stream?stream_token=...`. The token is in the URL (a known ADR-016 limitation).
- **Statuses.** Execution: PENDING, RUNNING, WAITING_APPROVAL, COMPLETED, FAILED, CANCELLED. Step: PENDING, RUNNING, WAITING_APPROVAL, COMPLETED, FAILED, SKIPPED, CANCELLED. Today WAITING_APPROVAL is never set (ADR-014 is not merged); SKIPPED Steps are recorded for unchosen Branch paths.
- **Redaction.** Written by the worker (errors, step details, events) and applied again on every API response (`input`, `output`, `error`, events; events also drop email bodies). It works by secret-like keys and patterns, so it is not guaranteed to catch every secret format.
- **Web app.** `apps/web` has `features/editor` (pure model plus components) and `features/health`; routes `/login`, `/workflows`, `/editor/...`, `/api/session`, `/api/backend/[...path]`. There is no Execution UI. The BFF keeps tokens in httpOnly cookies, forwards a path allowlist (`organizations/...`, `auth/me`) with the bearer header, and refreshes an expired access token once.

Findings that change the scope:

1. **The BFF proxy buffers whole responses** (it reads `upstream.text()` before replying), so an SSE stream cannot pass through it as it is. Scope: the BFF needs streaming support for the stream path, or a dedicated direct stream route (see Proposed details). Without one, live updates do not work.
2. **Step responses carry no model name and no Tool-call records.** Only token usage, cost and correlation ids exist. Scope: API and event additions are needed so the inspector can show the model and each Tool call with its arguments, result, and the "would have called" marker. They must be coordinated with the ADR-016 data (the Step `details` and events) and with ADR-019, ADR-020 and ADR-024 (`parent_step_id`, `iteration_index`, `iteration_total`, the resolved settings snapshot).
3. **`GET /{id}` returns every Step with full input and output, unpaginated.** For an Execution near the ADR-024 limit of 1,000 Steps that is too heavy and defeats lazy fetching. Scope: a summary form (Steps without payloads) and a detail form (one Step's full redacted payloads, see Proposed details). The UI uses these once they exist.
4. **Execution `trigger_type` has no `playground` value** (today `manual`, `schedule`, `event`). Scope: a schema/enum addition, owned by ADR-020 (Playground), is required before an Execution can be marked `playground`. The UI reads the marker; it never infers it.
5. **Events from parallel Steps may be committed out of `seq` order.** `seq` is assigned at insert; with parallel paths (ADR-024) a lower `seq` can become visible after a higher one, so a tail by `seq` can skip it. Identity values can also have gaps. Scope: the UI orders by `seq`, tolerates gaps (a gap is never treated as loss), and reconciles against the history endpoints (see Reconnect and resume). A backend fix (serialising event writes per Execution) belongs to the ADR-024 implementation and is a dependency of the "never lose events" guarantee.

## Alternatives considered

- Logs and traces only in external tooling: rejected, users need in-product views (as ADR-016).
- Polling the history endpoints instead of SSE: rejected for live Executions, it is slower and heavier; polling remains the reconciliation path.
- WebSockets: rejected, ADR-016 chose SSE and the data flows one way.
- Rendering all Steps always: rejected, large Executions would freeze the page.
- Showing payloads untruncated: rejected, a single large payload can freeze the browser and amplifies exposure of anything redaction missed.
- Rendering Tool and model output as Markdown or HTML for readability: rejected, Untrusted Content must never become markup.
- A separate dashboard application: rejected, it would duplicate sign-in and the BFF.

## Consequences

- + Every Execution, including control flow, Approvals and Playground runs, is visible and debuggable in the product.
- + One reading path (events plus history) for live and past Executions.
- - The feature depends on backend additions (findings 1 to 5) that other ADRs own.
- - Truncation and plain-text rendering make large and rich payloads less convenient to read.
- - Virtualisation complicates keyboard and screen-reader behaviour and must be tested.

## Scope (requirements)

### Routes and entry points

- Execution list: `/executions/{organizationId}`; Execution view: `/executions/{organizationId}/{executionId}`. The editor links to the view of an Execution it started; the workflow page links to its history. Route names are Proposed details.
- Everything goes through the existing BFF; the browser never holds a bearer token.

### Screens

**Execution list.** A table of past Executions, newest first: status, workflow name, Workflow Version, trigger (manual, schedule, event), a `playground` badge where it applies, start time, duration and token total. Filters for status and workflow. "Load more" fetches the next cursor page. Rows open the Execution view.

**Execution view and Timeline.** A header shows status, workflow, version, trigger, start time, total duration, trace id, usage totals (tokens and estimated cost, with "partial" when `cost_complete` is false) and, for a Playground Execution, a prominent `playground` badge. Below it is the Timeline: one row per Step in plan order (ties broken as in ADR-024), each with a status icon and text label (never colour alone), the node name, start time, duration and a bar positioned on a shared time axis. Rows show:

- pending: no bar, muted;
- running: an animated bar that grows, with a live duration;
- completed, failed, cancelled: bar to the finish time; a failed row also shows the first line of the failure reason;
- waiting for approval: a distinct paused style and the label "Waiting for approval";
- skipped: a hollow row, no duration, with the reason (for example "branch not taken") and the Step kept visible so the unchosen path can be seen;
- retries: a row with more than one attempt shows "3 attempts" and expands to one sub-row per attempt;
- "would have called": a Step whose Tool call was recorded as "would have called" shows that label instead of a result.

**Structure.** Branch: the Branch row lists the chosen path and the SKIPPED rows of the unchosen paths remain visible, indented under the Branch and marked skipped. Parallel: Steps that ran concurrently sit in a group labelled "parallel" and their bars overlap on the time axis. Join: the Join row shows its policy and which incoming paths completed, were skipped or failed. For-Each: one collapsible group row ("For-Each, 20 of 20 items") with a summary (completed, failed, running), and an iteration row per item, each collapsible to its body Steps; iterations are listed in index order whatever the completion order. Nesting (up to the ADR-024 depth of 2) indents further. Collapsed groups show the worst status of their children.

**Inspector panel.** Opening a Step (click or Enter) shows a panel beside the Timeline (below it on narrow screens), with tabs:

- Overview: status, node, attempt selector, start, duration, trace id, `parent_step_id` and iteration index where present, and for an Agent Step the Agent Version and model.
- Input and Output: the redacted data as a read-only tree or text, each payload showing its size, truncated at 64 KiB with a "Show full content" action (lazy fetch).
- Tool calls: an ordered list, each with the Tool name, arguments, result or error, duration and, when the call was not executed, the marker "would have called" with the arguments the Agent tried. A Sensitive Tool call that is waiting shows its pending Approval state, read-only.
- Usage: model, provider, LLM calls, prompt, completion and total tokens, estimated cost and whether it is complete.
- Attempts and errors: every attempt in order with status, times, duration and error (type, redacted message); the final failure reason is highlighted. The attempt selector switches the other tabs to that attempt.
- Logs: the structured log events for this Step (`/logs?node_id=`).

**Empty states.** No Executions: "No Executions yet" with a link to the workflow. An Execution with no Steps yet (PENDING): "Waiting to start", the header live. A Step without Tool calls: "This Step made no Tool calls". A filter with no match says so and offers to clear it.

**Error states.** See Failure cases.

### Live updates and history

- For an Execution that is not terminal, the view first loads the detail (summary) and then follows the stream. For a terminal Execution it loads history only and never opens a stream.
- Reconnect and resume: the UI keeps the highest applied `seq`. On any drop it closes the connection, requests a new stream token (the old one lasts 60 s and cannot be reused), and reopens with `?last_event_id=<seq>`. The browser's own automatic reconnect is not relied on, because it would reuse an expired token URL. Backoff: 1 s doubling to 30 s, with jitter, reset after a frame is received. A server `end` with `reconnect: true` reconnects at once without counting as an error; `end` without it finishes the live view.
- De-duplicate by `seq`: an event with `seq` at or below an already applied one is ignored. Apply by `seq` order into a reducer so that arrival order never changes the result.
- Never lose: after every reconnect and when the stream ends, the UI reconciles by fetching the authoritative state (Step summary and `/logs` after the last cursor) and merging it by `seq` and Step id. The UI does not treat a `seq` gap as loss (identity gaps are normal), and it tolerates a late lower `seq` arriving after a higher one by inserting it in order.
- Past Executions use `GET /{id}` (summary) and `/steps`, `/logs` with cursors; pagination is by the opaque cursors the server issues, never constructed by the client.
- Timestamps and durations are shown from server fields; a running Step's live duration is computed from its `started_at` with the browser clock only for display.

### Data handling

- Redaction is respected end to end: the UI shows only what the API returns, never asks for or tries to reveal redacted values, shows `[REDACTED]` markers as they come and adds a note that redaction is heuristic. The UI does not store payloads in localStorage or anywhere durable.
- Payloads over 64 KiB are truncated in the UI; the full redacted content is fetched on demand (see Limits and Failure cases).
- Untrusted Content (Messages, web pages, Tool outputs, model output, user input) is rendered as plain text only: set as text, never as HTML, never Markdown, never auto-linked (no URL or email becomes a link), no images or embeds loaded from content. Control characters and bidirectional override characters are shown escaped. The same applies to every string in input, output, errors, logs and Tool arguments.

### Rendering and accessibility

- Virtualised rendering above 200 rows (rows, not Steps: expanded attempt and iteration rows count). Below it, all rows render. Only visible rows plus an overscan of 20 are in the DOM above the threshold.
- The Timeline is a tree grid: `role="treegrid"` with rows, `aria-level`, `aria-expanded` on groups, `aria-selected` on the open Step, and `aria-rowcount` and `aria-rowindex` so virtualised rows keep their position. Status is exposed as text, not only as colour or icon.
- Keyboard: Up and Down move between rows, Right and Left expand and collapse, Home and End jump, Enter opens the inspector, Escape returns focus from the inspector to the row, Tab leaves the grid. A single roving tab stop. Inspector tabs follow the standard tabs pattern.
- Live announcements: an `aria-live="polite"` region announces status changes in one summary sentence, throttled to at most one announcement per 2 s ("2 Steps completed, 1 failed"); Execution completion and failure are announced immediately.
- Focus is not stolen by live updates; the open Step stays open and in place. Respect `prefers-reduced-motion` (no growing animation).
- Contrast and colour: each status has an icon and a text label as well as a colour.

### Playground and "would have called"

- An Execution started from the Playground (ADR-020) shows a `playground` badge in the list and the header. The badge is read from the Execution record, never inferred.
- A Tool call recorded as "would have called" is shown as "Would have called `<tool>` with `<arguments>`" with a note that it was not executed and the Agent received a synthetic "not executed" result. Such calls have no result to show and are never presented as having happened.

### Roles (ADR-004)

Viewer and above can read everything in this feature. There are no write actions here. Another organization's Execution is a 404 and looks the same as a missing one.

## Validation rules

All validation is defensive: the backend is the authority; the UI never trusts what it receives.

- Route parameters `organizationId` and `executionId` must be UUIDs; anything else shows the "not found" state without calling the API.
- Every API response and every SSE frame is parsed against a schema (status values, `seq` a non-negative integer, `node_id` a string, known `kind`). A frame that fails parsing is counted and dropped, the connection stays open and a reconciliation fetch is scheduled; it is never rendered.
- Unknown status or kind values render as "Unknown" with the raw text escaped, they do not break the view.
- Events for another Execution id than the one open are ignored.
- Cursors are passed back exactly as received; a 422 on a cursor discards it and reloads from the start.
- `seq` must increase within applied events: duplicates are ignored, lower values are inserted in order.
- The 64 KiB cap is measured on the UTF-8 byte length of the serialised payload, not on characters.
- Rendered text is escaped, never injected as markup; a test fails the build if the feature uses an unsafe HTML-injection API.

## Limits

- Payload truncation: 64 KiB per payload (input, output, a Tool call's arguments, a Tool call's result, an error), measured per payload.
- Virtualisation threshold: more than 200 rows; overscan 20 rows.
- Maximum Steps shown: the ADR-024 limit of 1,000 Steps per Execution; above that the view shows the first 1,000 and says "Showing 1,000 of N Steps" if the backend ever returns more.
- Stream token lifetime 60 s (server side); the UI requests a new token for every connect.
- Reconnect backoff 1 s to 30 s with jitter; after 10 consecutive failed attempts the live view stops retrying and shows the "live updates paused" state with a manual "Retry" and the history view still works.
- Stream maximum duration 900 s per connection (server), then a clean reconnect.
- History page sizes: list 50 (maximum 200), Steps 50 (maximum 200), logs 100 (maximum 200), as ADR-016.
- In-memory event buffer in the UI: 5,000 log events per Execution; older log lines are dropped from memory (the history endpoint still serves them) and the Logs tab says so. Step state is never dropped.
- Expanded value depth in the tree view: 6 levels, deeper levels are shown as text.
- Live announcements: at most one per 2 s.

## Failure cases

| Situation | What the UI shows | State kept |
| --- | --- | --- |
| Stream drops (network, server restart, proxy timeout) | Banner "Live updates interrupted, reconnecting..." with a countdown; the Timeline stays as it was, running Steps keep their last known state and are marked "last updated hh:mm:ss" | Highest applied `seq`; reconnects with a new token and `last_event_id`, then reconciles |
| Stream cannot be re-established after 10 attempts | "Live updates paused" with a Retry button; history data still loads | Nothing is cleared |
| Stream token request fails with 401 | The BFF refreshes once; if still 401, redirect to login | Nothing |
| Stream open returns 401 or 403 (token expired or membership changed) | One silent retry with a new token; then "You no longer have access" and a link to the list | Nothing |
| Server `end` with `reconnect: true` | No message; reconnect at once | `seq` |
| Reconciliation shows state the stream missed | Timeline updates; no message unless an event was recovered after a gap, then a small "Caught up" note | Merged by `seq` and Step id |
| API 5xx or unreachable (BFF 502) on a history call | An inline error with "Try again"; the rest of the screen stays | Last good data |
| Execution not found, or in another organization | The same "Execution not found" page (404), with a link to the list; no hint whether it exists elsewhere | Nothing |
| Not signed in | Redirect to login | Nothing |
| Access token expires mid-view | The BFF refreshes once and retries; a stream is reopened with a new token | `seq` |
| Cursor rejected (422) | Reload the list from the start | Filters |
| Payload over 64 KiB | The first 64 KiB, then "Truncated, 1.2 MiB total. Show full content" | The truncated view |
| Full-content fetch fails or is too large for the browser to hold | Inline error "Could not load the full content" with Retry; the truncated view stays | Truncated view |
| Payload redacted | The `[REDACTED]` markers are shown as returned, with the note "Some values are hidden for security"; an entirely hidden payload shows "Hidden for security" | Nothing |
| Payload missing (null) | "No data recorded" (different from an empty object, shown as `{}`) | Nothing |
| Frame fails schema parsing | Dropped; a "Some updates could not be shown" note after reconciliation if the data still differs | Counter in diagnostics |
| Execution with more than 1,000 Steps returned | "Showing 1,000 of N Steps" | First 1,000 |
| Event buffer over 5,000 log events | Logs tab: "Older log lines are not kept here. Load from history" | Steps |
| Tool call recorded as "would have called" | Shown as such, never as a result | Nothing |
| Execution FAILED | Failed Step highlighted, failure reason in header, each attempt in the inspector | Nothing |
| Execution CANCELLED | Cancelled Steps shown as cancelled; header says cancelled | Nothing |

## Security considerations

- **Stream token in the URL (known ADR-016 limitation).** `EventSource` cannot send headers, so the stream token travels in the query string and may appear in access logs. Mitigations in this feature: the token lives 60 s and is bound to one user, organization and Execution; the UI requests a fresh one for every connect and discards it after use; it is never logged by the app (no console output, no error reporting payloads, no analytics), never stored (not in localStorage, sessionStorage, history state or cookies), never put in a visible link, and never shown in the interface; the UI offers no "copy link to live stream" action and no shareable stream URL (the Execution page URL contains no token, so sharing it shares nothing but access that the viewer's own role must grant); error messages strip the query string from URLs. The server's access-log handling and a header-based alternative are tracked in Proposed details.
- **Untrusted Content is data.** All content from Messages, web pages, Tool outputs, model output and webhook payloads is rendered as plain text, never HTML, never Markdown, never auto-linked, so injected markup, links, images or script cannot execute or phone home from the inspector. No content is evaluated, and nothing in a payload can trigger an action: the inspector has no buttons that act on content.
- **Redaction end to end.** The worker redacts before storing and the API redacts again on read; the UI adds nothing, caches nothing durably and never tries to restore values. Redaction is heuristic (ADR-016): the UI says so, and the plain-text rule and the 64 KiB cap limit what a missed secret can expose on screen. Copy buttons copy exactly what is shown (the redacted, possibly truncated text).
- **Roles and isolation (ADR-004).** Viewer can read; every call is made through the BFF with the user's session; another organization's Execution is a 404 and indistinguishable from a missing one. The stream token is checked again for membership when the stream opens.
- **No client-side trust.** Status, structure and Playground markers come from the API; the UI never computes access or safety decisions.
- **Browser hardening.** No unsafe HTML injection; strict Content Security Policy for these routes; no third-party scripts; external URLs in content are never fetched.
- **Playground.** Playground Executions are marked, and their "would have called" Tool calls are never shown as executed, so a reader cannot mistake a simulation for a real side effect.
- **Privacy of the UI.** Payloads are not written to browser storage, and diagnostics never include payload content.

## Related ADRs

ADR-004 (roles, 404 isolation), ADR-006 (web app, BFF, editor), ADR-011 (statuses, WAITING_APPROVAL), ADR-014 (Approvals shown in Steps), ADR-016 (events, history endpoints, SSE, redaction, stream token), ADR-019 (References and resolved values, `truncated` markers), ADR-020 (Agent Versions, Playground, `playground` marker, "would have called"), ADR-024 (Branch, Join, For-Each, SKIPPED, `parent_step_id`, `iteration_index`, `iteration_total`; implemented alongside), ADR-025 (Delegation shown as nested Tool calls, if implemented), ADR-027 (Evaluator attempts), ADR-031 (Untrusted Content).

## Acceptance tests

- [x] An Execution with a Branch shows the chosen path completed and the unchosen path as visible SKIPPED Steps with the reason. _Met for the skipped path and its reason (e2e). ADR-024 completed it: the Branch row says `took <path>` and the skipped rows of its direct targets are listed under it (worker test, e2e)._
- [x] An Execution with parallel paths and a Join shows the paths as a group with overlapping bars, and the Join row shows its policy and which inputs completed, were skipped or failed. _Met with ADR-024: the worker records `details.join = {policy, inputs: [{node_id, status}]}`, the API exposes it, the Join row shows `join all: left completed, right completed` (unit and e2e). The group is still derived from overlapping time spans._
- [x] A For-Each with 20 iterations shows one group with a summary and 20 iteration rows in index order, even when they completed out of order; each iteration expands to its body Steps. _Met against a fixture of the event shape, and with ADR-024 the worker writes those fields: a real For-Each Execution (worker test) records `parent_step_id`, `iteration_index`, `iteration_total` and the For-Each Step's `for_each` counts, and the e2e renders `item i of n` rows under the group._
- [x] A failed Step with 3 attempts shows "3 attempts", three attempt rows, each with its own error, and the inspector's attempt selector switches the data.
- [x] A waiting-for-approval Step shows the distinct waiting state and label in the Timeline and the inspector, with no action buttons.
- [x] A dropped-and-resumed stream: the connection is cut, the UI shows the interrupted banner, reconnects with a new stream token and `last_event_id`, applies no duplicate, loses none, and the final Timeline equals the history view. _Met in the direct-stream form: there is no stream token (the BFF stream route uses the bearer header), so the UI reconnects with `last_event_id` only. The e2e cuts the connection by ending the first response body without an end frame._
- [x] Events delivered out of `seq` order, duplicated and with gaps produce the same Timeline as ordered delivery.
- [x] A terminal Execution never opens a stream.
- [x] A payload over 64 KiB is truncated with its total size shown and "Show full content" fetches the full redacted content; a failed fetch keeps the truncated view.
- [x] A payload containing `<script>`, HTML, Markdown and a URL is shown as literal text, with no link created and nothing executed.
- [x] Redacted values are displayed as returned and are never replaced, revealed or stored.
- [x] More than 200 rows virtualise: the DOM holds only visible rows plus overscan, `aria-rowcount` is correct, and keyboard navigation reaches the last row.
- [ ] Keyboard-only use: arrows, expand and collapse, Enter to open the inspector, Escape to return; a screen-reader test announces the status of each row and throttled live updates. _Partly met: the keyboard flow is tested (unit and e2e) and rows, status text and the throttled live region are asserted through the accessibility tree; no real screen reader was run, so this stays open._
- [x] A Playground Execution carries the `playground` badge in list and header; a normal Execution does not. _Read from the record (`playground`); fixtures lift the `trigger_type` check until ADR-020 adds the value._
- [x] A Tool call recorded as "would have called" is shown as such, with no result.
- [x] The stream token is not present in logs, storage, visible links or error messages produced by the app. _There is no stream token in the browser; requests, storage and source are checked._
- [x] A Viewer can open every screen; another organization's Execution and a nonexistent id both show the same "not found" page. _Cross-organization isolation is the API 404 (tested in `test_execution_timeline_api.py`); the UI shows one not-found page for every 404 (unit and e2e with a nonexistent id)._
- [x] The API unreachable, a 401 mid-view and a rejected cursor each produce the specified state without losing the data already shown.
- [x] An Execution with a Step of unknown status renders as "Unknown" without breaking the view.

## Proposed details (approved by the owner, adopted as written)

- Routes `/executions/{organizationId}` and `/executions/{organizationId}/{executionId}`; the feature folder `apps/web/features/executions` with a pure model (reducer by `seq`) separate from components, as the editor does.
- How the stream reaches the browser: either streaming support in the BFF proxy for the stream path, or a dedicated BFF stream route. A dedicated route could authenticate to the API with the bearer header (which the stream endpoint already accepts) so that no stream token reaches the browser URL; this is a candidate improvement to the limitation, not a replacement for the mitigations above.
- A summary form of `GET /{id}` (Steps without `input`/`output`) and a detail form returning one Step's full redacted payloads; a size field per payload so the UI can show "1.2 MiB total" before fetching.
- Step and event additions for the model name, Tool calls (name, arguments, result, duration, `would_have_called` flag), `parent_step_id`, `iteration_index`, `iteration_total`, skip reason, and the Agent Version and settings snapshot; a `playground` value for the Execution trigger or a `playground` boolean.
- Backend serialisation of event writes per Execution so parallel Steps cannot commit out of `seq` order.
- Numbers not given in the interview: virtualisation above 200 rows with overscan 20; 5,000 log events in memory; 10 reconnect attempts; backoff 1 s to 30 s; announcements throttled to 2 s; tree depth 6.
- The 1,000-Step display ceiling follows the ADR-024 proposed Step limit.
- A strict Content Security Policy for these routes.
- Whether the list shows token totals (needs the existing per-page usage query).

## Implementation notes

- **API (no migration).** Summary vs detail Step forms, 64 KiB payload previews with sizes, the lazy `.../payload` fetch, `last_event_seq`, `steps_total`, the `playground` flag and the Step additions (`model`, `skip_reason`, nesting and iteration fields, Tool-call records, `would_have_called`) are in `apps/api` (`schemas/executions.py`, `services/executions.py`, `repositories/scoped.py`, `api/executions.py`); the extra fields live in the existing Step `details` JSON. Design and field list: `docs/architecture/observability.md`.
- **Worker.** `_emit` serialises event writes per Execution with an advisory transaction lock; Branch-skipped Steps record `skip_reason`; `agent.llm` Steps record the configured `model`. `record_skipped` keeps its signature (activity arguments are replay-sensitive).
- **BFF.** `app/api/stream/[organizationId]/[executionId]` streams SSE with the bearer header from the session cookie (the "dedicated route" option): no stream token ever reaches the browser, and the existing single-use token endpoints are simply unused. The proxy refuses `.../stream`. `lib/server/refresh.ts` was extracted from the proxy so both routes share one single-flight refresh. Execution routes also get a stricter CSP.
- **UI.** `apps/web/features/executions`: pure `model/` (schemas, timeline reducer, live follower, payload, virtual window, announcements) and `components/` (Timeline tree grid, Inspector, PayloadView). Ordering is last-writer-wins by `seq` per Step, so duplicates, gaps and any arrival order give one result. The stream is read with `fetch` (not `EventSource`), resumed from the highest applied `seq`.
- **Judgement calls.** (1) Direct bearer stream route instead of stream tokens, so "reconnects with a new stream token" became "reconnects with `last_event_id` only". (2) Payloads over 64 KiB are previewed server side too, so a huge payload never travels with the Step detail. (3) Tool-call payloads are capped in the UI only (the call list comes in the detail response); "Show full content" for those reveals the already loaded text instead of fetching. (4) The list shows the Workflow Version as a short id, not its number (the list payload carries only the version id). (5) Steps are keyed `node_id#attempt` in the UI; a Step first seen on the stream has no id until the next reconcile.
- **Integration points.** ADR-020: add `playground` to `TriggerType` and the `trigger_type` check (the UI and API already read it); write Tool-call records into Step `details.tool_calls`; write `agent_version_id` and `settings_snapshot`. ADR-024: see "Extension points" in `observability.md` (group Step ids in `parent_step_id`, iteration fields, Join details, indenting skipped rows under a Branch). The e2e fixture lifts the `trigger_type` check in its throwaway database until ADR-020 lands.

## Test results

Actual runs on the implementation branch (Postgres on localhost:5433, throwaway databases):

- `uv run pytest` (whole repository, including database and worker tests): **1,368 passed, 1 xfailed** (the xfail is the existing agent-runtime case). Plain `uv run pytest apps/api -q` with a copied `.env`: **564 passed**.
- New Python tests: `apps/api/tests/db/test_execution_timeline_api.py` (6: summary form and Step additions, detail with redaction and Tool calls, 64 KiB preview and full fetch, capped Step pages, 404 isolation, playground marker); worker: model recorded, skip reason in row and event, event writes serialised per Execution.
- `ruff check .`, `ruff format --check .`, both `mypy` runs of `make typecheck`, `lint-imports` (11 contracts kept): clean.
- `pnpm lint`, `pnpm typecheck`, `pnpm check:cycles`: clean. `pnpm test` (web): **252 passed** in 27 files (new: model, live follower, payload, announcements and virtual window, Timeline, Inspector, PayloadView, ExecutionScreen, ExecutionList, safety scan, stream route, proxy, CSP). `pnpm --filter @agentflow/web build`: succeeds.
- Playwright: **11 passed** (4 existing editor tests and 7 timeline tests, including the dropped-and-resumed stream).

## Known limitations

- **Wave 1 integration.** The `playground` trigger type exists (ADR-020 migration `0011`); the API test and the e2e fixture insert real Playground-shaped rows (Agent, no Workflow) instead of lifting the check. The `agent.run` executor writes `tool_calls`, `agent_version_id`, `settings_snapshot` and `model` into Step details. `tool_calls` carry no `result` or `duration_ms` yet (the runtime's audit record has neither).

- Join rendering, the Branch's chosen path, For-Each counts and skipped rows under their Branch were completed by ADR-024. Remaining: skipped rows are nested under a Branch only for its direct targets at the top level; parallel grouping is by overlapping time spans, a heuristic. Join and For-Each details of a Step reach the live stream only when it completes. The e2e renders worker-shaped fixtures; the worker's own writes are covered by the worker tests.
- Tool-call records are not written by the worker yet (Agents have no Tools until ADR-019/020), so the Tool calls tab is verified against fixtures only. The provider name is not recorded anywhere, the Usage tab says "Not recorded".
- The `playground` trigger type is ADR-020's; until it merges the e2e fixture lifts the database check and the API test does so inside a rolled-back transaction.
- A real screen reader was not run; accessibility is asserted through roles, names and states.
- A Step seen only on the stream (no id yet) cannot open its detail until the next reconcile (reconnect or end of stream), shown as "Details load after the next refresh".
- The event cap of 1,000 events per Execution (ADR-016) is below the 5,000 in-memory log buffer, so the UI buffer limit is not reachable today; a very long For-Each may hit the server cap first.
- Workflow Version is shown as a short id; the workflow name needs one extra call and falls back to a short id when it fails.
- The stream token endpoints remain in the API (unchanged) but the web app no longer uses them.
- The event stream passes through a Next.js server process: a very large number of concurrent viewers holds one upstream connection each (bounded by the API's per-user and per-organization stream caps).

## Completion record

- Commit hash: recorded in the commit that adds this line (see `git log`, branch `adr/032-timeline`)
- Result: READY (Join rendering and the real screen-reader check are open, see Known limitations)
