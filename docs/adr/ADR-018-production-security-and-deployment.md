# ADR-018: Production security and deployment

- **Status:** Proposed (not implemented)
- **Phase:** 6 – Product Completion
- **Priority:** Critical
- **Depends on:** ADR-001 to ADR-017
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Harden and deploy: production images, CI/CD, secrets management, rate limiting, CORS/security headers, backups, scanning and incident procedures.

## Context

Final gate before production use.

## Alternatives considered

- Manual deploys: rejected.

## Consequences

- + Repeatable, secure releases.
- - Ongoing maintenance of scanning and runbooks.

## Scope (requirements)

- Production Docker images; CI/CD; secrets management.
- Rate limiting; CORS and security headers.
- Backup/recovery; migration deployment strategy.
- Structured observability; dependency vulnerability scanning.
- Incident response and rollback documentation.

## Acceptance tests

- [ ] Auth bypass; cross-tenant; CSRF; SSRF; OAuth security; secret leakage; rate limits.
- [ ] Dependency and container scanning.
- [ ] Final: clean build, deployment, backup/restore verified, health checks, worker recovery, end-to-end workflow; production readiness report.

## Implementation notes

_To be completed after implementation._

## Test results

_To be completed after implementation (actual command output summary, not assumptions)._

## Known limitations

_To be completed after implementation._

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
