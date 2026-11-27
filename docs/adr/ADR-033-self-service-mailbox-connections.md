# ADR-033: Self-service mailbox connections

- **Status:** Implemented (pending approval)
- **Phase:** 7 – Agent Platform
- **Priority:** High
- **Depends on:** ADR-004, ADR-013, ADR-019, ADR-023, ADR-028
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Every person connects their own Gmail with a **Connect Gmail** button. The result is a **Personal Connection**: only its owner can use it, and Admins and Owners can see that it exists and revoke it, never use or read it. One Google OAuth app (client ID, client secret, public base URL) is configured once for the organization by an Owner or Admin in a settings screen; its secret is encrypted like an LLM provider key, write-only and never shown again. Environment variables stay an optional fallback. Access stays read-only (`gmail.readonly`); nothing here can send mail.

An execution acts as exactly one person, its **acting user**, and the worker refuses any connection whose owner is not that person:

| Execution                | Acting user                                              |
| ------------------------ | -------------------------------------------------------- |
| Manual run, Playground   | the person who started it (`workflow_executions.created_by_id`) |
| Scheduled run (ADR-015)  | the schedule's creator (`workflow_schedules.created_by_id`) |
| Webhook run (ADR-028)    | the webhook's creator (`webhooks.created_by_id`)         |

The acting user is read from those rows by the worker, never from request, workflow or tool data. If none is known the run fails closed. The owner must still be a member of the organization, so a person who left cannot keep a mailbox working through schedules or webhooks they created.

## Context

ADR-013 built the connector framework for one Admin connecting one mailbox, with Google credentials in the server's environment. The product will be used by a company of 200 or more people on Google Workspace. Per-person environment files with Google credentials cannot work, a shared Admin mailbox would give every workflow author access to that person's mail, and a mailbox is private data (ADR-031).

### Facts found in the code

- `integration_connections.connected_by_id` already records who connected an account. It becomes the owner; no new owner column is needed.
- The unique constraint was `(organization, provider, account)`: a second person connecting the same mailbox would have taken over the first person's row. It becomes `(organization, provider, account, owner)` (migration `0017`).
- The tool runner already resolved a connection with the organization's id in the query (another organization's connection is simply not found). The execution's acting user was never consulted, and `ToolIdentity.actor_user_id` was never set by the worker.
- Validation (`check_tool_nodes`, `check_integrations`) is pure: it reports a connection as unusable when the caller's `ValidationContext` does not list it. The two builders of that context, `ToolService.validation_context` (API) and `PostgresExecutionStore.load_version` (worker, at run start), listed every active connection of the organization.
- The web BFF drops `Set-Cookie`, and its session cookies are `SameSite=Strict` on path `/api`, so a Google redirect (a cross-site top-level navigation) cannot carry them.

## Alternatives considered

- **A shared organization mailbox that Admins connect (ADR-013 as it was):** rejected. Every author could read one person's mail through a workflow.
- **Admins may use any connection "for support":** rejected by the owner decision. Admins can revoke, not read.
- **Per-person Google credentials in env files:** rejected: not workable for 200 people.
- **Domain-wide delegation with a service account:** rejected: it gives the platform read access to every mailbox in the domain, the opposite of personal consent.
- **A new `scope` column (`personal` / `organization`) on connections:** rejected for now. All Gmail connections are personal; a column can be added when a shared-connection kind (for example a Slack workspace) needs it.
- **A new `acting_user_id` column on executions:** rejected. The three trusted rows above already answer the question, and a copy could drift from them.
- **Public API-origin callback (`https://api.../integrations/gmail/callback`):** rejected: it needs a second public origin and the binding cookie would not reach it. The redirect goes to the web app, which hands it to the API.

## Consequences

- + Each person's mail is reachable only by that person's own workflows. Admins are not a path to anyone's mailbox.
- + No Google credentials in per-person files; the Admin pastes one OAuth client into a settings screen.
- + An Internal Workspace app needs no Google verification or security assessment.
- - A workflow that uses a personal connection runs only as its owner. A schedule created by Alice reads Alice's mail; if Bob copies the workflow he must select his own connection.
- - A webhook or schedule whose creator leaves the organization stops being able to use their mailbox until someone who owns a connection recreates it.
- - Changing the Google client ID or secret invalidates existing refresh tokens: people reconnect once.
- - Connections that existed before this ADR belong to whoever connected them (usually an Admin); everyone else must connect their own.

## Scope (requirements)

- **Ownership rule, enforced at execution time.** The tool connection resolver (`PostgresConnectionResolver`) resolves a connection only when `connected_by_id` equals the execution's acting user, the owner is still a member, the connection is `active`, and it belongs to the execution's organization. Otherwise it is "not available". The caller's claimed user is ignored whenever an execution id is present.
- **Validation tells the truth.** `ToolService.validation_context` lists only the caller's own active connections; `load_version` lists only the acting user's. Someone else's connection id (or an expired or revoked one) is `MISSING_CREDENTIALS`.
- **API.** Every member lists their own connections (`GET .../integrations?mine=true`); Admins and Owners also list everyone's with the owner's email. A connection that is not yours is `404` for an Editor or Viewer; for an Admin it is visible, but using it (check, read mail) is `403`. Connecting, re-authorizing, checking and disconnecting one's own needs the new permission `integrations:connect` (Editor and up). Revoking anyone's needs `integrations:manage` (Admin, Owner) and is audited with `revoked_by_admin`. `integrations:mail_read` no longer exists: mailbox content is gated by ownership, not by a role.
- **Organization Google app.** `GET/PUT/DELETE /organizations/{org}/integrations/google-app`. Every member reads the status (`configured`, `source`: `organization`, `environment` or `none`); Admins and Owners also read the client ID, the public base URL and the redirect URI, never the secret. Saving needs `integrations:manage`; the secret is required the first time and optional afterwards. Audit entries `google_app.configured`, `google_app.updated`, `google_app.removed` record the client ID, base URL and whether the secret changed, never the secret.
- **Redirect URI** is derived, never typed: `<public base URL>/api/integrations/gmail/callback`. The base URL must be a plain origin; `https` is required except for `localhost`.
- **Connecting before the Admin configured the app** is a `503` with the message "the Google app is not configured; ask an Admin to set it up in Settings". The web page disables the button with the same explanation.
- **Callback.** The browser lands on the web app (`/api/integrations/gmail/callback`), whose route hands `state`, `code` and the browser-binding cookie to the API and redirects to `/settings/connections?connected=gmail` or `?error=<fixed code>`; no raw JSON, no code or state in the redirect. The connect route relays the API's binding cookie re-scoped to that path.
- **Web.** `/settings/connections` (my connections, Connect Gmail, Disconnect, Reconnect; for Admin and Owner a read-only all-connections table with Revoke), `/settings/google-app` (client ID, write-only secret, public base URL, the redirect URI to copy, status, a Google Console checklist), links on `/workflows`, and a Connection dropdown on tool nodes that lists only my usable connections by account email.
- **Worker refresh.** A token refresh uses the organization's own Google app (secret decrypted in memory), then the environment connector.

## Acceptance tests

- [x] An Editor connects their own Gmail; a Viewer cannot; two people can connect the same mailbox as separate connections.
- [x] A member lists only their own connections; an Admin or Owner lists everyone's with the owner; an Editor never sees a peer's connection (404).
- [x] Nobody but the owner can use a connection: not an Admin, not an Owner, not a peer (service and API, Google never called).
- [x] An Admin or Owner can revoke anyone's connection; it is audited and the credentials are wiped; a peer or Viewer cannot.
- [x] Worker: a manual run uses the starter's connection; a schedule uses its creator's; a webhook uses its creator's; another person, an Admin, an unknown acting user, an unknown execution, a person who left the organization, another organization, a revoked or expired connection all fail closed.
- [x] A caller's claimed user is ignored when an execution names the acting user.
- [x] A rejected refresh marks the owner's connection `expired` and does not resolve.
- [x] Validation (API validate endpoint and the worker's re-validation) reports someone else's, a revoked and an unknown connection as `MISSING_CREDENTIALS`.
- [x] Organization Google app: Owner and Admin configure; Editor and Viewer get 403; members see only configured or not; the secret is never in a response, audit entry, log or 422 body and is stored only as ciphertext; the secret is required first and optional later; unsafe base URLs are refused; one organization cannot see another's; the environment remains a fallback.
- [x] Connecting without a configured app is a clear 503; the redirect URI is derived from the base URL.
- [x] End to end (fake Google, real Postgres and workflow engine): Admin configures the app, Alice connects, Bob and the Admin cannot validate or run with her connection (the run is refused before anything executes, Google never asked for mail), Alice's `mailbox.read` workflow validates, runs through the worker and returns her messages.
- [x] BFF connect and callback routes: binding cookie relayed and re-scoped, fixed error codes, nothing secret in the redirect, cross-site requests refused.
- [x] Web: connections page, Google app screen (write-only secret, derived redirect URI, checklist, read-only for non-admins), editor Connection dropdown with the existing tests unchanged.

## Security considerations

- **Mailbox content is private data (ADR-031).** Ownership is checked in the worker at the moment of use, in the database query path, not only in the UI or in validation. Validation is advisory; the resolver is the gate.
- **Fail closed.** An unknown acting user, a missing execution row or a missing owner membership resolves nothing.
- **Admins cannot use connections.** `integrations:manage` allows listing and revoking. The API refuses `check` and mail reads to a non-owner Admin with 403; the worker never resolves their id.
- **The Google client secret** is sealed with the ADR-013 cipher (key id stored beside it), decrypted only in memory to build a connector, and absent from responses, audit details, logs and validation errors (the request model has no cross-field validators, so a 422 never echoes it). The web form clears it after sending and never fills it from the server. Rotating `AGENTFLOW_ENCRYPTION_KEYS` follows the existing rules; a secret whose key was removed behaves as "not configured".
- **Login CSRF on the OAuth flow** is unchanged: the single-use `state`, PKCE and the HttpOnly browser-binding cookie of ADR-013. The BFF relays the cookie as `HttpOnly`, `SameSite=Lax`, path-scoped to the callback route, because the web app's session cookies (`SameSite=Strict`) are not sent on Google's redirect.
- **Open redirect.** The callback route redirects only to a fixed path on `PUBLIC_ORIGIN` (or the request origin) with a fixed set of status codes.
- **Read-only Gmail**: the connector requests `gmail.readonly` only and has no send, label or delete call. Nothing in this ADR changes that.
- **Revocation by an Admin** discards the stored credentials and revokes the grant at Google (best effort), exactly like the owner's own disconnect.

## Implementation notes

- Migration `0017`: table `organization_google_apps` (one row per organization, `encrypted_client_secret`, `encryption_key_id`, `public_base_url`, `updated_by_id`) and the new account uniqueness on connections.
- API: `app/services/google_app.py` (`GoogleAppService`, `OrgConnectors`, base URL rules), `app/services/integrations.py` (ownership rules, owner-scoped listing, per-organization connectors in the callback), `app/services/tools.py` (own-connections validation context), routes in `app/api/integrations.py`, permission `integrations:connect`, error `GoogleAppNotConfiguredError`.
- Worker: `worker/acting_user.py` (acting user and membership queries), `PostgresConnectionResolver` (ownership, org Google app), `PostgresExecutionStore.load_version(…, execution_id)`.
- Tools package: `ConnectionResolver.resolve(…, execution_id=, acting_user_id=)`; `InMemoryConnectionResolver.add(…, owner_user_id=)`.
- Web: `features/connections/*`, `app/settings/connections`, `app/settings/google-app`, BFF `app/api/integrations/[provider]/{connect,callback}`, `ConfigPanel` Connection dropdown.
- Runbook for the Google Console: [integrations architecture](../architecture/integrations.md), section "Organization Google app (Internal Workspace app)".

## Test results

Run in the ADR-033 worktree against the shared Postgres on localhost:5433 (DB tests use a throwaway database), with no network access and no Google credentials. 
- `uv run pytest` (apps/api, apps/worker, all packages): **2904 passed**, 1 skipped, 1 xfailed. New: 18 Google app settings, 9 personal connection API, 15 worker resolver and revalidation (real Postgres), 1 end-to-end, 1 tools-package ownership test, plus 10 existing tests adjusted to the ownership model.
- `uv run mypy` (both runs of `make typecheck`): no issues (381 and 111 source files). `lint-imports`: 11 contracts kept, 0 broken. `ruff check` is clean for everything this ADR touched.
- `pnpm lint`, `pnpm typecheck`, `pnpm check:cycles`, `pnpm build`: clean. `pnpm test`: 17 + **423 passed** (24 new: 10 BFF route, 11 Google app and connections screens, 5 editor and panel).
- Not run: `make ci`, the Docker image builds, `make test-infra`, any real Google call, a browser walkthrough.
- Pre-existing and not touched here: `scripts/demo_tech_news.py` and `scripts/schedule.py` (added by the demo-scripts commit) fail `ruff check` and `ruff format --check`.

## Known limitations

- **No real Google call was made.** Everything runs against a fake. The Internal user type, consent screen wording and the redirect URI exactness are documented from Google's published behaviour and unverified against the live console.
- `agent.run` nodes have no Connection field in the editor yet: an Agent that needs a mailbox connection gets it only from a node whose `connection_id` is set in the definition. The worker enforces ownership for them identically.
- A workflow saved with one person's connection fails validation for everyone else; there is no "run as" or shared-connection feature.
- A schedule or webhook whose creator is unknown (a schedule created before creators were recorded) acts as nobody and cannot use a personal connection.
- Existing connections made by Admins under the old model stay with the Admin who connected them; they are not migrated to anyone else.
- The all-connections table has no pagination (limit 1000) and no filter.
- Changing the Google app invalidates the old refresh tokens; there is no bulk "ask everyone to reconnect" notice beyond the Expired status.
- `ValidationContext` stays organization-agnostic: the API and worker each build it from the acting person's own connections, so two code paths must keep matching (covered by tests on both).
- The BFF connect route and callback route do not set `Secure` on the binding cookie unless `COOKIE_SECURE` or production is set, like the session cookies.

## Completion record

- Branch: `adr/033-mailbox-connections`
- Result: READY (pending approval)
