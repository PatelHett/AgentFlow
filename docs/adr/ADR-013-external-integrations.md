# ADR-013: External integrations

- **Status:** Implemented (pending approval)
- **Phase:** 4 – Execution Engine
- **Priority:** High
- **Depends on:** ADR-012
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Provide a connector framework with OAuth 2.0 (PKCE where supported), encrypted credentials, refresh and revocation; Gmail first (read-only), then Slack and Google Calendar.

## Context

Workflows need external data; credentials are high-value targets.

## Alternatives considered

- Store tokens plaintext: rejected.
- Service-account-only access: rejected for user data.

## Consequences

- + Reusable connector contract.
- - OAuth app review requirements for Google scopes.

## Scope (requirements)

- Connector interface; OAuth authorization code flow with PKCE.
- Encryption at rest; refresh; revocation; status monitoring.
- Minimum scopes; normalized errors; mock connectors.
- Gmail MVP: connect, fetch permitted unread messages, metadata, content, handle expired credentials, disconnect. No sending.

## Acceptance tests

- [x] OAuth state validation; CSRF protection; token encryption.
- [x] Refresh; revocation; expired credentials; permission denial; mock integration.

## Security considerations

- Never store plaintext access or refresh tokens.

## Implementation notes

Full design, flow diagram and the Google OAuth client runbook: [integrations architecture](../architecture/integrations.md).

- New shared package `packages/integrations` (`agentflow_integrations`): `Connector` interface, `MailConnector`, `GmailConnector` (scope `gmail.readonly` only, no send), `MockMailConnector`, PKCE and `state` helpers, Fernet `CredentialCipher` (key ids, rotation), normalized `ConnectorError`/`ErrorCode`. An import-linter contract forbids it from importing `app` or `worker`.
- API: `oauth_states` table (Alembic `0003`), `ConnectionService` and `OAuthCallbackService`, routes to start-connect, callback, list, status, check and disconnect; new permissions `integrations:read` (all roles) and `integrations:manage` (Admin, Owner). Another organization's connection is `404`.
- Security: `state` stored only as a SHA-256 hash, single use via one atomic `UPDATE`, 10 minute expiry, bound to user and organization; PKCE verifier stored encrypted; tokens exist as Fernet ciphertext only; tokens never logged, returned or placed in errors; provider error bodies are discarded.
- Email content is returned as inert untrusted data with a `content_trust` marker; the prompt-injection handling rules for later consumers are documented. No HTTP route returns email content.
- Settings: `AGENTFLOW_ENCRYPTION_KEYS`, `AGENTFLOW_GOOGLE_CLIENT_ID`, `AGENTFLOW_GOOGLE_CLIENT_SECRET`, `AGENTFLOW_GOOGLE_REDIRECT_URI`, `AGENTFLOW_OAUTH_STATE_TTL_SECONDS` (empty placeholders in `.env.example`, passed to the API container in compose). The API image now also copies `packages/integrations`.
- Existing tests adjusted: the "every route requires authentication" test allows the OAuth callback (authenticated by `state`). The plaintext-column test needed no change (new columns are `state_hash` and `encrypted_*`).

## Test results

Run in the ADR-013 worktree against the shared Postgres on localhost:5433 (DB tests use a throwaway database), with no network access:

- `uv run pytest`: **412 passed** (335 existing + 77 new: 39 in `packages/integrations/tests`, 9 OAuth flow, 14 connection API, 15 credential protection).
- `uv run ruff check .` and `ruff format --check .`: clean.
- `uv run mypy` (both runs of `make typecheck`, with the new paths): no issues (98 + 43 source files).
- `uv run lint-imports`: 8 contracts kept, 0 broken.
- `pnpm lint`, `pnpm typecheck`, `pnpm test` (2 passed), `pnpm check:cycles`: clean.
- `infrastructure/tests/test_compose_config.py`: 30 passed. The Docker image build and the full-stack `make test-infra` were not run.

## Known limitations

- **No real Google call was made.** All Google OAuth and Gmail traffic is faked with `httpx.MockTransport`; the Google endpoint shapes follow Google's documentation but are unverified against the live service. Follow the runbook to try a real mailbox.
- Google OAuth app verification (and, for the restricted Gmail scope, a security assessment) is needed beyond Testing mode with named test users; in Testing mode refresh tokens expire after 7 days.
- Only Gmail and the mock connector exist; Slack and Google Calendar are later work. Only listing unread messages and reading one message are implemented; no pagination, attachments, mark-as-read or incremental sync; HTML bodies are returned raw.
- The callback is a browser redirect without a bearer token. The `state` is therefore also bound to the browser that started the flow: start-connect sets an HttpOnly, SameSite=Lax, path-scoped, short-lived cookie (`af_oauth_<state hash prefix>`, Secure outside dev/test) whose nonce is stored hashed in `oauth_states.browser_binding_hash`; without a bearer token the callback must present it, otherwise the generic invalid-state `400` (nothing consumed). With a bearer token the user binding applies instead. A flow started through a proxy that drops `Set-Cookie` cannot complete without a bearer token. The callback URL carries the one-time code: uvicorn's access log redacts `code`, `state` and other sensitive parameters, and callback, connect and token responses send `Cache-Control: no-store` and `Referrer-Policy: no-referrer`.
- `check` is a manual endpoint; there is no scheduled background monitoring (needs ADR-011/015). Refresh happens lazily on use, not proactively. Concurrent refreshes of one connection are not serialized (both would succeed at Google; last write wins).
- Key rotation is lazy, but `make db-reencrypt` (`python -m app.reencrypt`, `services/credential_rotation.py`) re-seals every connection under the primary key so old keys can be removed; it reports connections that no configured key can decrypt. A connection whose key was removed answers `409 reconnect_required` (never a 500) and is left untouched. A malformed key setting behaves like a missing one (`503`). Pending `oauth_states` verifiers are not re-sealed (10 minute life). Fernet keys live in environment settings, not a KMS.
- Revoked or expired connections keep their row and require reconnecting; `oauth_states` rows are not purged.
- The code exchange fails with a typed `400` (`insufficient_scope`, `missing_refresh_token`) when Google's granular consent omits `gmail.readonly` or offline access; no connection is created. Re-authorizing an existing connection (`POST .../connect?reauthorize=<id>`) does not need a free plan slot; authorizing a different account at the limit is rejected at the callback (`402`) after the Google round trip.
- Mail content (`list_unread`, `read_message`) needs `integrations:mail_read` (Admin, Owner), not `integrations:read`; no route exposes it yet.
- Provider-side `invalid_grant` is treated as `expired` and cannot be distinguished from a user-revoked grant.
- The ADR-011 agent may add Alembic `0004`; `0003` here is `oauth_states`.

## Completion record

- Commit hash: tip of `feature/adr-013-integrations` (see `git log`)
- Result: READY (pending approval)
