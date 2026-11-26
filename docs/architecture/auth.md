# Authentication and authorization (ADR-004)

Backend-issued sessions that are OIDC-ready. The frontend never decides anything about access; every protected request is authenticated and authorized by the API.

## Flow

```mermaid
sequenceDiagram
    participant C as Client
    participant A as FastAPI
    participant P as OidcProvider
    participant DB as Postgres
    C->>A: POST /auth/login {credential}
    A->>P: verify(credential)
    P-->>A: identity (email, name)
    A->>DB: find/create user, insert auth_sessions (refresh hash)
    A-->>C: access token (15 min) + refresh token
    C->>A: request + Authorization: Bearer access
    A->>DB: session live? (not revoked, not expired)
    A->>DB: membership of {org} -> OrgScope(role)
    A-->>C: 200 / 401 / 403 / 404
    C->>A: POST /auth/refresh {refresh}
    A->>DB: rotate refresh hash (old token dies)
    C->>A: POST /auth/logout
    A->>DB: revoked_at = now
```

## Tokens and sessions

- **Access token:** HS256 JWT (`sub` user, `sid` session, `iat`, `exp`, `iss`), 15 minutes, never longer than the session. Valid only while its `auth_sessions` row is live, so logout and revocation are immediate.
- **Refresh token:** 256-bit random, stored only as SHA-256. Rotated on every refresh; presenting a rotated token again revokes the whole session and is audited (`auth.refresh_token_reused`), so the client must log in again. Session lifetime is an absolute 30 days.
- **Provider:** `OidcProvider.verify(credential) -> OidcIdentity`. `DevOidcProvider` accepts `dev:<email>[:<name>]` without verification and fails closed: the API refuses to start with it unless `AGENTFLOW_ENVIRONMENT` is explicitly `development` or `test` (no default; `.env.example` and the dev compose overlay set `development`). `LocalOidcProvider` (ADR-018, `AGENTFLOW_AUTH_PROVIDER=local`) accepts `local:<email>:<password>` for operator-provisioned users whose scrypt hashes are in the `AGENTFLOW_LOCAL_USERS` secret (`email:hash` lines); unknown users and wrong passwords give the same error and cost the same time, there is no self-registration, reset or MFA. The fail-closed rule applies to the dev provider only, so production runs `local` with `AGENTFLOW_ENVIRONMENT=production` set explicitly. The provider is built only for `/auth/login` (503 when unavailable), never for authenticated routes. Add a real OIDC provider as another implementation behind `AGENTFLOW_AUTH_PROVIDER`. Login and refresh are rate limited ([security](security.md)).
- **Settings (env, `AGENTFLOW_` prefix):** `AUTH_SIGNING_KEY` (required for auth, >= 32 chars, never defaulted or committed), `AUTH_PROVIDER`, `ACCESS_TOKEN_TTL_SECONDS`, `SESSION_TTL_SECONDS`, `INVITATION_TTL_SECONDS`.

## Authorization

| Permission         | Owner | Admin | Editor | Viewer |
| ------------------ | :---: | :---: | :----: | :----: |
| read org/workflows |  yes  |  yes  |  yes   |  yes   |
| write workflows    |  yes  |  yes  |  yes   |   no   |
| manage members     |  yes  |  yes  |   no   |   no   |
| manage invitations |  yes  |  yes  |   no   |   no   |
| read mail content  |  yes  |  yes  |   no   |   no   |

Anything not granted is denied. Extra rules: only an Owner can grant, revoke or remove ownership, change an Admin's role, remove an Admin or grant Admin (also by invitation), so Admins manage Editors and Viewers only; an organization always keeps at least one Owner; invitations cannot grant Owner.

Responses: no/invalid/expired/revoked token -> 401 (`WWW-Authenticate: Bearer`); insufficient role -> 403; not a member of the organization, or resource in another organization -> 404; bad invitation -> 400; conflicts (last owner, taken slug) -> 409. Error bodies are fixed strings.

## Where the code lives

`api/` (routers, `get_principal`, `get_org_scope`, error mapping) -> `services/` (`auth`, `tokens`, `oidc`, `authorization`, `organizations`, `invitations`, `workflows`) -> `repositories/` (`auth`, `org_members`, ADR-003 scoped repositories) -> `models/auth.py`. `get_org_scope` is the only place an `OrgScope` is created for a request: principal + membership row, with the role read from the database every time. Every route except `/health`, `/auth/login`, `/auth/refresh` depends on `get_principal` (checked by a test).

## Invitations

Admin/Owner creates an invitation (email + role); the response contains the plaintext token once. Only its SHA-256 is stored. The invited user, logged in with the same email, posts the token to `/invitations/accept`. Acceptance is one atomic conditional update (single use, unexpired, unrevoked) followed by the membership insert; every failure returns the same 400.

## Hardening of token-bearing traffic

`/auth/login`, `/auth/refresh`, the OAuth callback, connect and invitation creation answer with `Cache-Control: no-store` and `Referrer-Policy: no-referrer` (middleware in `api/headers.py`). The uvicorn access log filter `app/core/log_redaction.py` redacts the value of `code`, `state` and any parameter whose name suggests a secret (token, secret, password, credential, signature, auth, key).

## Secrets

The signing key exists only in backend settings. Nothing under `apps/web` or `packages` references it, and API responses (including `/openapi.json` and errors) contain neither it nor stored hashes; tests enforce both. Limitations are listed in the ADR.
