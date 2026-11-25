# ADR-003: Database architecture

- **Status:** Proposed (not implemented)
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

- [ ] Migration runs on an empty database.
- [ ] Migration upgrade and downgrade work.
- [ ] Foreign keys enforced.
- [ ] Tenant isolation tests pass.
- [ ] Workflow versions are immutable.
- [ ] Indexes are created.
- [ ] Repository CRUD tests pass.

## Security considerations

- Never trust client-supplied `organization_id` without membership check.
- DB constraints for key invariants.
- No plaintext API tokens stored.

## Notes

- Deliver ER diagram and migration documentation.

## Implementation notes

_To be completed after implementation._

## Test results

_To be completed after implementation (actual command output summary, not assumptions)._

## Known limitations

_To be completed after implementation._

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
