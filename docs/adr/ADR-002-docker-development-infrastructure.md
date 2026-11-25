# ADR-002: Docker development infrastructure

- **Status:** Proposed (not implemented)
- **Phase:** 1 – Foundation
- **Priority:** Critical
- **Depends on:** ADR-001
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Containerize all infrastructure (PostgreSQL, Redis, Temporal, Temporal UI) and application services (API, web, worker) with Docker Compose, with separate dev and prod configurations.

## Context

Reproducible local environments are required so every contributor and CI run the same stack. Temporal and Postgres are non-trivial to install by hand.

## Alternatives considered

- Local installs: rejected, not reproducible.
- Kubernetes locally (kind/minikube): rejected, excessive for development.
- Devcontainers only: complementary, not a replacement for Compose.

## Consequences

- + One-command startup and reset.
- + Parity between dev and CI.
- - Docker required; slower file watching on macOS.

## Scope (requirements)

- Docker Compose configuration.
- PostgreSQL with persistent volume.
- Redis.
- Temporal and Temporal UI.
- Health checks for infrastructure services.
- Application containers for API, web and worker.
- Configuration via `.env` files.
- Separate development and production compose configurations.
- Correct startup order using `depends_on` with health conditions.
- Startup, shutdown and reset commands (Makefile).

## Acceptance tests

- [ ] `docker compose config` validates.
- [ ] All infrastructure containers start healthy.
- [ ] PostgreSQL accepts connections.
- [ ] Redis responds to health checks.
- [ ] Temporal server is reachable.
- [ ] Temporal UI is accessible.
- [ ] Data survives container restarts.
- [ ] Application containers can reach infrastructure services.

## Security considerations

- Dev credentials are non-production defaults only.
- Ports bound to localhost in dev.

## Implementation notes

_To be completed after implementation._

## Test results

_To be completed after implementation (actual command output summary, not assumptions)._

## Known limitations

_To be completed after implementation._

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
