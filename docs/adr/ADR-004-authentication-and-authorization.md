# ADR-004: Authentication and authorization

- **Status:** Proposed (not implemented)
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

- [ ] Unauthenticated requests return 401.
- [ ] Unauthorized actions return 403.
- [ ] No cross-organization workflow access.
- [ ] Viewers cannot modify workflows.
- [ ] Editors cannot manage membership.
- [ ] Revoked sessions are rejected.
- [ ] No secrets exposed to frontend code.
- [ ] Unit and integration tests.

## Security considerations

- Short-lived tokens; secure, httpOnly cookies where sessions are used.

## Implementation notes

_To be completed after implementation._

## Test results

_To be completed after implementation (actual command output summary, not assumptions)._

## Known limitations

_To be completed after implementation._

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
