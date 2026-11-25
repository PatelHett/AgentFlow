# ADR-002: Docker development infrastructure

- **Status:** Implemented (pending approval)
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

- [x] `docker compose config` validates.
- [x] All infrastructure containers start healthy.
- [x] PostgreSQL accepts connections.
- [x] Redis responds to health checks.
- [x] Temporal server is reachable.
- [x] Temporal UI is accessible.
- [x] Data survives container restarts.
- [x] Application containers can reach infrastructure services.

## Security considerations

- Dev credentials are non-production defaults only.
- Ports bound to localhost in dev.

## Implementation notes

- Compose split: `docker-compose.yml` (base) + `.dev.yml` + `.prod.yml`; Makefile targets `up`, `down`, `reset`, `logs`, `ps`, `up-prod`, `down-prod`, `compose-config`, `test-infra`.
- Postgres 17 and Redis 8 (AOF on) on named volumes; Temporal server 1.32.2 + UI 2.58.1 with Postgres persistence.
- `temporalio/auto-setup` stopped at 1.29.x, so schema and namespace are created by one-shot jobs using `admin-tools`.
- Temporal's config loader does not expand env vars; `infrastructure/temporal/start.sh` renders a template at start with literal, YAML-quoted replacement.
- Secrets have no defaults in compose (`${VAR:?}`); dev defaults live only in `.env.example`.
- Host ports default to 5433 / 6380 / 7233 / 8233 / 8000 / 3000 and are bound to 127.0.0.1 in dev.
- Worker gets a minimal entrypoint (wait for Temporal, idle) until ADR-011.
- Also: `output: standalone` and `outputFileTracingRoot` for the web prod image; `.import_linter_cache/` ignored.
- Seams agreed with the user: stack health, data persistence, app-to-infra connectivity, compose config contract.

## Test results

- `make test-infra`: **44 passed** (30 compose config contract tests for dev and prod, 14 integration tests on a real stack with fresh volumes). Persistence is proven by removing and recreating containers (new container id, data intact), Postgres by password-authenticated TCP from a second container plus a wrong-password rejection.
- `make check` (ruff, mypy, ESLint, Prettier, tsc, lint-imports, madge, pytest, vitest, next build): passes; pytest 10 passed, vitest 2 passed.
- Manual: production overlay built and started healthy; api, web and worker run as non-root `agentflow`; only `web` publishes a port; web served "API operational".
- Code review follow-ups applied: persistence tests now recreate containers (`restart` keeps the container filesystem and proved nothing), Redis named volume asserted, secret-literal test no longer has a blind spot, schema job passes the password via `SQL_PASSWORD` instead of argv, infrastructure docs list every decision.
- Failures found and fixed during the work: Temporal could not start because `${VAR}` was not expanded in its config; dev web container lacked `tsconfig.base.json`; one test asserted text that the Temporal UI shell does not contain (replaced with a check that the UI API lists the `default` namespace).

## Known limitations

- Temporal health check is a TCP check; real cluster health is verified by `temporal-namespace` and the tests.
- Dev containers are not tested for hot reload behavior.
- The worker container is a placeholder until ADR-011.
- Prod overlay has no TLS, reverse proxy or secret manager (ADR-018). Images are not scanned yet.
- Infra tests need Docker and ~1 minute; they are not part of `make check`.
- Passwords containing newlines are not supported by `start.sh`.
- Deferred to ADR-018 (from review): image digest pinning, Redis auth, `cap_drop`/`read_only`/resource limits, non-root dev containers, TLS reverse proxy.
- The worker health check only confirms the process is PID 1; it becomes a Temporal poller check in ADR-011.
- Postgres/Redis are started and healthy but not yet used by app code (ADR-003 onward).

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
