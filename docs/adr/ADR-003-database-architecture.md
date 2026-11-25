# ADR-003: Database architecture

- **Status:** Implemented (pending approval)
- **Phase:** 1 – Foundation
- **Priority:** Critical
- **Depends on:** ADR-002
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

PostgreSQL is the source of truth, accessed via SQLAlchemy 2.0 with Alembic migrations. Redis is used only for caching and transient coordination. All tenant data is scoped by organization.

## Context

AgentFlow is multi-tenant SaaS. Tenant isolation, immutable workflow versions and auditability must be enforced at the data layer, not only in application code.

## Alternatives considered

- Schema-per-tenant: rejected, operational overhead.
- Row-level security only: deferred; organization scoping in queries plus constraints for MVP, RLS may be added in ADR-018.
- NoSQL store: rejected, relational integrity needed.

## Consequences

- + Strong integrity via FKs and constraints.
- + JSONB flexibility for workflow config.
- - Every query must carry organization scope (enforced in repositories).

## Scope (requirements)

- Entities: users, organizations, organization_members, projects, workflows, workflow_versions, workflow_executions, execution_steps, agent_definitions, integration_connections, approval_requests, audit_logs.
- SQLAlchemy 2.0 and Alembic migrations.
- UUID primary keys; `created_at` / `updated_at`.
- Organization-level tenant isolation.
- Relationships, foreign keys and indexes.
- JSONB for versioned workflow config and execution metadata.
- Immutable workflow versions (DB-enforced).
- Seed data for local development.

## Acceptance tests

- [x] Migration runs on an empty database.
- [x] Migration upgrade and downgrade work.
- [x] Foreign keys enforced.
- [x] Tenant isolation tests pass.
- [x] Workflow versions are immutable.
- [x] Indexes are created.
- [x] Repository CRUD tests pass.

## Security considerations

- Never trust client-supplied `organization_id` without membership check.
- DB constraints for key invariants.
- No plaintext API tokens stored.

## Notes

- Deliver ER diagram and migration documentation.

## Implementation notes

- SQLAlchemy 2.0.58 (pinned; the resolver offered 2.1), Alembic 1.20.1, psycopg 3.3.9 (sync). Models in `app/models`, repositories in `app/repositories`, seed in `app/seed.py`, migration `apps/api/migrations/versions/0001_initial_schema.py`.
- Layers enforced by import-linter: main/seed -> api -> services -> repositories -> models -> schemas -> core.
- Tenant integrity is enforced twice: composite foreign keys `(child_fk, organization_id) -> parent (id, organization_id)` in the database, and `OrgScope`-based repositories in the application. `OrgScope` is issued only by `IdentityRepository.open_scope` after a membership check.
- `workflow_versions` and `audit_logs` are immutable via triggers (UPDATE, DELETE, TRUNCATE incl. CASCADE). `updated_at` is maintained by a trigger. Timestamps default to `clock_timestamp()`.
- Details, ER diagram and migration workflow: `docs/architecture/database.md`.
- Seams agreed with the user: migrations, DB constraints, tenant isolation, repository CRUD; sync psycopg; tests use the compose Postgres with a throwaway database per session.
- Also changed: `make test` now starts Postgres (db tests need it); Ruff excludes `.claude`; `.gitignore` ignores `.claude/worktrees/`.

## Test results

- `make check`: ruff, mypy (strict), ESLint/Prettier, tsc, lint-imports (3 contracts kept), madge, **pytest 119 passed**, vitest 2 passed, next build OK.
- Database tests (`apps/api/tests/db`, 115 incl. API tests): migrations (empty-DB upgrade, upgrade/downgrade/upgrade round trip, trigger functions removed on downgrade, index existence, model-vs-migration drift check with a verified negative control), constraints (FKs, uniques, checks, immutability incl. `TRUNCATE ... CASCADE`, composite-FK tenant integrity, no plaintext credential columns), tenant isolation across all 7 org-scoped repositories (read, update, delete from another org, client-supplied `organization_id` rejected, scope refused to non-members), repository CRUD with JSONB round trips, seed idempotency.
- Failures found and fixed on the way: PostgreSQL's 63-character identifier limit (explicit short constraint names), `now()` ties in ordering (switched to `clock_timestamp()`), plain `TRUNCATE` refused by FKs before the trigger fires (test now uses `CASCADE`), alphabetical CHECK evaluation order.

## Known limitations

- Single revision `0001`; no data-migration safety tested on populated databases. Production migration strategy is ADR-018.
- Row-level security is not enabled (deferred to ADR-018 as decided); raw SQL outside the repositories can still read across organizations. The composite foreign keys protect writes only.
- No GIN indexes on JSONB until a query needs them.
- Roles are checked at the database as strings; permission logic arrives with ADR-004.
- Repositories do not yet check the caller's role (viewers can write through them); authorization is ADR-004.
- Tests require a running Postgres (`make db-up`); they fail loudly rather than skip when it is unavailable.
- Redis is not used by application code yet.

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
