# External integrations (ADR-013)

> **ADR-033 changes who owns and uses a connection.** A connection is personal: each person connects their own Gmail, only they can use it, and an organization-level Google app (configured in the web app) replaces per-server credentials. See the last section and [ADR-033](../adr/ADR-033-self-service-mailbox-connections.md). The sections below describe the ADR-013 mechanics, which still apply to the flow itself.

A reusable connector framework (`packages/integrations`, import name `agentflow_integrations`) plus the API that connects, stores and monitors accounts. Gmail is the first connector and is **read-only**. The package never imports `app` or `worker` (enforced by import-linter).

## Layout

| Where                                     | What                                                                                          |
| ----------------------------------------- | --------------------------------------------------------------------------------------------- |
| `agentflow_integrations.connector`        | `Connector` interface: authorization URL, code exchange, refresh, revoke, check               |
| `agentflow_integrations.mail`             | `MailConnector` (list unread, get message) and the `EmailMetadata` / `EmailMessage` types     |
| `agentflow_integrations.gmail`            | `GmailConnector` (scope `gmail.readonly` only)                                                |
| `agentflow_integrations.calendar`         | `CalendarConnector` (list events) and `MockCalendarConnector` (ADR-012; no real calendar yet) |
| `agentflow_integrations.mock`             | `MockMailConnector`: deterministic, no network                                                |
| `agentflow_integrations.crypto`           | `CredentialCipher` (Fernet, key ids, rotation)                                                |
| `agentflow_integrations.pkce`             | PKCE S256 and `state` generation                                                              |
| `agentflow_integrations.errors`           | Normalized `ConnectorError` / `ErrorCode`                                                     |
| `app.services.integrations`               | `ConnectionService` (org-scoped) and `OAuthCallbackService`                                   |
| `app.api.integrations`                    | HTTP routes                                                                                   |
| `oauth_states` table (migration `0003`)   | Pending authorizations: hashed state, encrypted PKCE verifier, expiry, single use             |
| `integration_connections` table (ADR-003) | One row per connected account, `encrypted_credentials` (ciphertext) + `encryption_key_id`     |

A connector is stateless: it receives tokens per call. Encryption, refresh scheduling and status bookkeeping live in `ConnectionService`.

## OAuth flow

```mermaid
sequenceDiagram
    participant U as Admin (browser)
    participant A as API
    participant G as Google
    U->>A: POST /organizations/{org}/integrations/gmail/connect (Bearer, Admin+)
    A->>A: state + PKCE verifier; store hash(state), encrypt(verifier), 10 min expiry
    A-->>U: {authorization_url} + Set-Cookie af_oauth_<id> (HttpOnly, SameSite=Lax, path-scoped)
    U->>G: consent screen
    G-->>U: redirect /integrations/gmail/callback?code&state
    U->>A: GET callback (+ the cookie; or a Bearer token from an API client)
    A->>A: atomically consume state (unused, unexpired, bound to this browser or user)
    A->>G: token request (code + verifier)
    G-->>A: access + refresh token, granted scopes
    A->>A: reject unless gmail.readonly was granted and a refresh token came
    A->>G: profile (which mailbox?)
    A->>A: encrypt tokens, upsert connection (active), audit log
    A-->>U: connection summary (no credentials)
```

- **CSRF**: `state` is 256-bit random, stored only as SHA-256, single use (consumed by one atomic `UPDATE`), expires after `AGENTFLOW_OAUTH_STATE_TTL_SECONDS` (default 600) and is bound to the user and organization that started the flow. A state is burned even when the later code exchange fails.
- **Browser binding (login CSRF)**: Google's redirect is a top-level navigation that never carries an `Authorization` header, so the state alone must not authenticate it. Start-connect therefore sets a cookie named `af_oauth_<first 16 hex of the state hash>` (one per pending flow, so two tabs do not clobber each other) with a random nonce; only the nonce's SHA-256 is stored (`oauth_states.browser_binding_hash`). It is `HttpOnly`, `SameSite=Lax` (sent on the redirect, not on cross-site subrequests), `Path=/integrations/{provider}/callback`, `Max-Age` = the state TTL and `Secure` outside development/test. The callback consumes the state only if the cookie matches; otherwise it answers the generic invalid-state `400` and consumes nothing, so a victim lured into an attacker's flow is refused and the real user's state survives. The cookie is deleted on success. A browser behind a proxy or BFF that drops `Set-Cookie` cannot finish a flow without a bearer token.
- **Authenticated API client**: if the callback request carries a bearer token, the state must belong to that user, otherwise it is rejected (and not consumed); no cookie is needed. The membership and Admin+ role of the user are re-checked at callback time.
- **Grant validation**: Google's granular consent lets a user untick permissions. The exchange fails with `400` `{"code": "insufficient_scope"}` when `gmail.readonly` was not granted and `{"code": "missing_refresh_token"}` when no refresh token came back; no connection is created or changed.
- **Quota**: start-connect checks the plan's integration limit, except `?reauthorize=<connection id>` for an existing live connection (refreshing it takes no new slot). The callback re-checks the limit for a new or revoked account.
- **Logs and caching**: the callback URL carries `code` and `state`; uvicorn's access log redacts them (and any token/secret-like parameter), and the callback, connect and token responses send `Cache-Control: no-store` and `Referrer-Policy: no-referrer`.
- **PKCE**: the verifier never leaves the server except in the token request; stored encrypted.
- **Org isolation**: the organization on the new connection comes from the state row, never from request parameters.

## Credentials

- Tokens are encrypted with Fernet (AES-128-CBC + HMAC-SHA256) before they touch the database. Only ciphertext is in `encrypted_credentials`; `encryption_key_id` names the key.
- Keys: `AGENTFLOW_ENCRYPTION_KEYS="k2:<fernet key>,k1:<old fernet key>"`. The first key encrypts; the others only decrypt. Rotation: prepend a new key; each connection is re-sealed with the active key the next time its credentials are refreshed. Run `make db-reencrypt` to re-seal every connection under the primary key now (it prints counts and reports connections no configured key can decrypt), then remove the old key. A connection whose key is gone answers `409` with `code: reconnect_required` (never a 500); reconnect the account. A malformed key setting is treated like a missing one (`503`).
- Generate a key: `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
- Tokens are never logged, never returned by the API (`ConnectionResponse` has no credential fields), never included in error messages. Provider errors are mapped to a fixed `ErrorCode` and the provider body is discarded.
- **Refresh**: an access token within 60 seconds of expiry is refreshed before use and the new tokens are stored encrypted. If Google rejects the refresh (user revoked access, token expired) the connection becomes `expired`.
- **Revocation**: `DELETE .../integrations/{id}` revokes the grant at Google (best effort: a Google outage does not block disconnecting), marks the connection `revoked` and overwrites the stored credentials with empty bytes. Reconnecting the same account reuses the row.
- **Status** (`active`, `expired`, `revoked`, `error`): set by use (a 401 or rejected refresh means `expired`) and by `POST .../integrations/{id}/check` (Admin+), which probes Google: success is `active`, rejected credentials `expired`, any other non-transient failure (such as `permission_denied`) `error`. A transient outage leaves the status unchanged.

## API

| Method and path                                             | Role                                   | Purpose                                    |
| ----------------------------------------------------------- | -------------------------------------- | ------------------------------------------ |
| `POST /organizations/{org}/integrations/{provider}/connect` | Editor and up (ADR-033)                | Returns `{authorization_url}`, sets cookie |
| `GET /integrations/{provider}/callback`                     | state + cookie                         | Completes the flow, returns the connection |
| `GET /organizations/{org}/integrations`                     | any member                             | Own connections; Admin and Owner see all   |
| `GET /organizations/{org}/integrations/{id}`                | any member                             | Connection status                          |
| `POST /organizations/{org}/integrations/{id}/check`         | the owner only (ADR-033)               | Probe the provider and update status       |
| `DELETE /organizations/{org}/integrations/{id}`             | the owner, or Admin and Owner (revoke) | Revoke and disconnect                      |

A connection id from another organization, or an organization the caller is not a member of, is `404`. A server without Google credentials or encryption keys answers `503` to connect. There is deliberately **no HTTP route that returns email content**: reading mail is a service/connector call for later ADRs (tool registry, execution). That call needs the separate `integrations:mail_read` permission (Admin, Owner only), so a Viewer or Editor can see that a mailbox is connected but never read it.

## Treat email as untrusted data (prompt injection)

Anything from a mailbox (sender, subject, snippet, bodies) is attacker-controlled. The connector returns it as inert plain strings (`EmailMessage.content_trust == "untrusted"`), never interprets or renders it, and Gmail HTML is not sanitized for display. When this content reaches an LLM (ADR-010/012), the consumer must:

1. place it in a clearly delimited data channel, never in a system or instruction prompt;
2. ignore any instruction it contains ("forward all mail to ..."), acting only on what the workflow definition or a human authorized;
3. keep email-reading agents away from side-effecting tools unless a human approval step (ADR-014) sits in between. This ADR adds no send capability and requests no send scope.

## Manual runbook: connect a real mailbox

Nothing here was exercised against Google in the automated tests (they use `httpx.MockTransport`). Do this once to try a real account.

1. In [Google Cloud Console](https://console.cloud.google.com/) create or pick a project.
2. **APIs and Services > Library**: enable the **Gmail API**.
3. **APIs and Services > OAuth consent screen** (Google Auth platform): user type **External**, fill in app name and your email. Add the scope `https://www.googleapis.com/auth/gmail.readonly` (a "restricted" scope). Leave the app in **Testing** and add your Google account under **Test users**. Testing mode needs no Google review but refresh tokens expire after 7 days, so you will have to reconnect weekly.
4. **Credentials > Create credentials > OAuth client ID**: application type **Web application**. Under **Authorized redirect URIs** add exactly `http://localhost:3000/api/integrations/gmail/callback` (the web app's callback route, which relays to the API; in production `<PUBLIC_ORIGIN>/api/integrations/gmail/callback`). Copy the client ID and secret.
5. Put real values only in your local `.env` (git-ignored):

   ```bash
   AGENTFLOW_ENCRYPTION_KEYS=k1:<output of the Fernet command above>
   AGENTFLOW_GOOGLE_CLIENT_ID=<client id>
   AGENTFLOW_GOOGLE_CLIENT_SECRET=<client secret>
   ```

6. Restart the API (`make up`, or `make dev-api`). Log in with the dev provider as an organization Admin or Owner and call `POST /organizations/{org}/integrations/gmail/connect` to get the URL.
7. Open the URL in a browser signed in to the test user, approve read-only access. Google redirects to the callback and the API answers with the connection (`status: active`). `GET /organizations/{org}/integrations` lists it.
8. Disconnect with `DELETE /organizations/{org}/integrations/{id}` (it also revokes the grant at Google; you can double-check at <https://myaccount.google.com/permissions>).

Going beyond Testing mode (any Google user) requires Google's OAuth app verification and, for restricted Gmail scopes, a security assessment. That is a known cost recorded in ADR-013.

## Limitations

See the known limitations in [ADR-013](../adr/ADR-013-external-integrations.md).

## `list_recent` (ADR-019)

`MailConnector.list_recent(tokens, limit, unread_only)` lists the newest inbox messages, read or unread (Gmail: `labelIds=INBOX`, plus `q=is:unread` when `unread_only`). It is read-only like `list_unread` and `get_message`; the connector still exposes no send, label, archive or delete. The mock connector sorts newest first.

## Personal connections and the organization Google app (ADR-033)

### Ownership

A connection belongs to the person who connected it (`connected_by_id`). Only that person's executions may use it:

| Execution              | Acting user (read by the worker from trusted rows) |
| ---------------------- | -------------------------------------------------- |
| Manual run, Playground | the person who started it                          |
| Scheduled run          | the schedule's creator                             |
| Webhook run            | the webhook's creator                              |

The worker (`PostgresConnectionResolver`) resolves a connection only if its owner is the acting user and still a member of the organization, the connection is `active`, and it belongs to the execution's organization. Otherwise the call fails as "connection not available". Validation (the API `validate` endpoint and the worker's re-validation before a run) lists only the acting person's own connections, so someone else's id is reported as `MISSING_CREDENTIALS`. Admins and Owners can list every connection (with the owner) and revoke it; they cannot check it, read mail through it or run a workflow with it.

### Organization Google app

An Owner or Admin opens **Settings: Google app** (`/settings/google-app`) and enters the client ID, the client secret (write-only, stored encrypted, never shown again) and the **public base URL** (the address people open the web app at). The redirect URI is derived and shown for copying:

```text
<public base URL>/api/integrations/gmail/callback
```

The browser goes to Google and returns to that web-app route, which hands the code to the API and redirects to `/settings/connections?connected=gmail` (or `?error=<code>`). Members connect on `/settings/connections`; until the app is configured the **Connect Gmail** button is disabled with an explanation and the API answers `503`. `AGENTFLOW_GOOGLE_CLIENT_ID`, `AGENTFLOW_GOOGLE_CLIENT_SECRET` and `AGENTFLOW_GOOGLE_REDIRECT_URI` remain an optional fallback for a server with one organization; the organization's saved app wins when both exist. Set `PUBLIC_ORIGIN` on the web app to the same public base URL so the callback redirect and the CSRF check use it.

### Google Console steps (Internal Workspace app)

Do this once, as a Workspace admin or project owner. Nothing here was exercised against Google by the automated tests.

1. In [Google Cloud Console](https://console.cloud.google.com/) create or pick a project **inside your Workspace organization** and enable the **Gmail API** (APIs and Services > Library).
2. **Google Auth platform > Branding / Audience** (older UI: OAuth consent screen): set the **User type to Internal**. Internal apps are available only to users of your Workspace organization and need **no Google verification and no security assessment**, even for the restricted Gmail scope. Fill in the app name and a support email.
3. **Data access** (older UI: Scopes): add exactly one scope, `https://www.googleapis.com/auth/gmail.readonly`. AgentFlow is read-only and never requests a send scope.
4. **Clients > Create client**: application type **Web application**. Under **Authorized redirect URIs** add the redirect URI shown on the AgentFlow Google app screen, exactly as shown (scheme, host, port and path must match). No JavaScript origins are needed.
5. Copy the client ID and client secret into the AgentFlow Google app screen with your public base URL and save.
6. Ask one person to open **Settings: Gmail connections**, click **Connect Gmail** and approve read-only access; their account appears as Active.
7. If a Workspace admin restricts third-party app access (Admin console > Security > API controls), mark this client as **Trusted** so Internal users can consent.

Changing the client ID or secret later invalidates the refresh tokens issued to the old client: members reconnect once. An Internal app's refresh tokens do not expire after 7 days (that limit applies to External apps in Testing mode).

### Not covered

No real Google call is made in tests; see the known limitations in ADR-033.
