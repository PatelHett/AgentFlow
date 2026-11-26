# ADR-004: Authentication and authorization

- **Status:** Implemented (pending approval)
- **Phase:** 1 – Foundation
- **Priority:** Critical
- **Depends on:** ADR-003
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Use a standards-based provider (managed OIDC or Auth.js session flow) for authentication, and organization-scoped RBAC with roles Owner, Admin, Editor, Viewer enforced by the backend.

## Context

Frontend authorization decisions are never trusted. Every API endpoint needs authenticated identity and organization-scoped permission checks.

## Alternatives considered

- Home-grown password auth: rejected, security risk.
- Global (non-org) roles: rejected, multi-tenant model requires per-org roles.

## Consequences

- + Consistent, centrally enforced authorization.
- - Dependency on an identity provider; invitation flow adds scope.

## Scope (requirements)

- Login, logout and session expiration.
- Organizations and memberships.
- Owner/Admin/Editor/Viewer roles.
- All backend endpoints protected.
- Organization-scoped resource authorization.
- Invitation-based membership.
- Refresh and session revocation where supported.

## Acceptance tests

- [x] Unauthenticated requests return 401.
- [x] Unauthorized actions return 403.
- [x] No cross-organization workflow access.
- [x] Viewers cannot modify workflows.
- [x] Editors cannot manage membership.
- [x] Revoked sessions are rejected.
- [x] No secrets exposed to frontend code.
- [x] Unit and integration tests.

## Security considerations

- Short-lived tokens; secure, httpOnly cookies where sessions are used.

## Implementation notes

- **Design (confirmed with the user):** backend-issued sessions that are OIDC-ready. FastAPI issues a short-lived HS256 access token (15 min) bound to a revocable server-side session row (`auth_sessions`, 30-day absolute expiry) plus a rotating opaque refresh token stored only as a SHA-256 hash. Every request re-checks the session row, so logout and revocation take effect immediately.
- **Pluggable identity provider:** `app/services/oidc.py` defines `OidcProvider`; `DevOidcProvider` (credential `dev:<email>[:<name>]`, no verification) is the only implementation. It fails closed: the API refuses to start (clear error in the lifespan) unless `AGENTFLOW_ENVIRONMENT` is explicitly `development` or `test`; an unset environment is not development (`Settings.environment` has no default; compose passes an empty value as unset). The provider is built only on the login path, so a provider problem is a `503` on `/auth/login`, never a 500 on authenticated routes. A real OIDC provider (Auth0, Keycloak, Entra) is one extra class plus a setting; sessions, tokens and RBAC do not change.
- **RBAC:** `app/services/authorization.py` maps role to permissions (default-deny). Enforced inside the services (not only in HTTP). Owner/Admin manage members and invitations; Editor writes workflows and projects; Viewer reads. Only an Owner may grant, revoke or remove ownership; the last Owner cannot be removed or demoted. Admins manage Editors and Viewers only: changing an Admin's role, removing an Admin and granting Admin (role change or invitation) need an Owner. Invitations can never grant Owner.
- **Organization scoping:** the only way a request obtains an `OrgScope` is `get_org_scope`: authenticated principal plus `IdentityRepository.open_scope` (membership row, role read fresh from the database on each request). The path organization id is only a selector; a non-member gets 404 (indistinguishable from a nonexistent organization). Resources of other organizations answer 404.
- **Default-deny:** every route except `/health`, `/auth/login` and `/auth/refresh` depends on `get_principal`; a test walks the route table to prove it.
- **Invitations:** `organization_invitations`, single-use (atomic `UPDATE ... WHERE accepted_at IS NULL AND revoked_at IS NULL AND expires_at > now RETURNING`), 7-day expiry, bound to the invited email, token stored only as a SHA-256 hash, one open invitation per org+email (a new one supersedes the old). The plaintext token is returned once, in the create response, and never listed.
- **Migration:** new revision `0002_auth_sessions_and_invitations` (0001 untouched); drift test and up/down round trip stay green. `organization_invitations` carries `organization_id` (FK, indexed); `auth_sessions` is user-level (like `users`) and has no organization. Both have `updated_at` triggers.
- **Endpoints:** `/auth/{login,refresh,logout,me}`, `POST/GET /organizations`, `/organizations/{org}/{projects,workflows,workflows/{id},members,members/{user},invitations,invitations/{id}}`, `POST /invitations/accept`. Mutations are audit-logged through `AuditLogRepository`.
- **Secrets:** `AGENTFLOW_AUTH_SIGNING_KEY` (>= 32 chars) comes only from settings/env; `.env.example` carries an empty placeholder. The frontend never receives it; a test scans `apps/web` and `packages` for the key name, `NEXT_PUBLIC_*SECRET/KEY/TOKEN` and the test key, and checks API responses (including `/openapi.json` and error bodies). No frontend code changes were needed.
- **Dependency added:** `pyjwt==2.10.1` (apps/api). Expiry and `iat` are validated against an injectable clock, so tests never sleep.
- **Existing test adjusted:** `test_no_column_can_hold_a_plaintext_credential` now allows column names ending in `_hash` (one-way hashes, ADR-004).
- Seams agreed with the user: API authentication, role matrix, cross-organization access, invitations and secrets. Details: `docs/architecture/auth.md`.

## Test results

- `uv run pytest` (whole repo): **272 passed**, of which 77 are new ADR-004 tests (session/authentication, role matrix and ownership rules, cross-organization access, invitations and secrets) and 195 were already there.
- `ruff check` and `ruff format --check`: clean. mypy strict: both runs of `make typecheck` clean. `lint-imports`: 5 contracts kept. `pnpm lint`, `pnpm typecheck`, `pnpm test` (2 passed), `pnpm check:cycles`: clean.
- Red-first: each seam's tests were written and shown failing before implementation. The cross-organization tests passed on first run because the `OrgScope` design built for the role-matrix slice already enforced isolation; they were not separately red.

## Known limitations

- No real OIDC provider is implemented (only the dev/mock one); production login is therefore unavailable until one is added. Account linking uses email as the identity key, which is only safe with an IdP that verifies email.
- Tokens are returned in JSON bodies and sent as `Authorization: Bearer`. There is no cookie flow, CSRF protection or login UI (out of scope); a browser client must hold the refresh token carefully.
- HS256 with one key: no key rotation or `kid` support yet.
- Refresh-token reuse revokes the whole session (token family) and writes an `auth.refresh_token_reused` audit entry in each organization the user belongs to (audit rows need an organization, so a user with no membership gets only a warning log). Rotated hashes are kept in `auth_rotated_refresh_tokens` (migration `0009_rotated_refresh_tokens`, cascade-deleted with the session, not pruned before then). Two truly concurrent refreshes with one token look like a replay to the loser, so the session is revoked and the client must log in again; there is no grace window. No "log out everywhere" or session listing endpoint. Expired session rows are not purged.
- No rate limiting or lockout on login, refresh or invitation acceptance (ADR-018 territory). Invitations are delivered by returning the token to the inviter; no email sending.
- Non-members receive 404 rather than 403 for organization routes (deliberate, avoids organization enumeration). 403 is returned for members whose role is insufficient.
- Role checks live in services; repositories themselves still do not check roles (see database.md).
- Because only the dev provider exists, the API cannot start in production until a real provider is added (deliberate fail-closed). `/auth/login` and `/auth/refresh` responses carry `Cache-Control: no-store` and `Referrer-Policy: no-referrer`; uvicorn's access log redacts sensitive query parameters (`app/core/log_redaction.py`).

## Completion record

- Commit hash: _filled in the final report_
- Result: READY (pending approval)
