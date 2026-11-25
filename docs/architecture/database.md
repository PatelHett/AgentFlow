# Database architecture (ADR-003)

PostgreSQL is the source of truth (SQLAlchemy 2.0, Alembic, psycopg 3, sync). Redis is for caching and transient coordination only and holds no authoritative data.

## ER diagram

```mermaid
erDiagram
    users ||--o{ organization_members : "joins"
    organizations ||--o{ organization_members : "has"
    organizations ||--o{ projects : "owns"
    projects ||--o{ workflows : "contains"
    workflows ||--o{ workflow_versions : "snapshots (immutable)"
    workflows ||--o{ workflow_executions : "runs"
    workflow_versions ||--o{ workflow_executions : "executes"
    workflow_executions ||--o{ execution_steps : "records"
    workflow_executions ||--o{ approval_requests : "pauses for"
    organizations ||--o{ agent_definitions : "owns"
    organizations ||--o{ integration_connections : "owns"
    users ||--o{ integration_connections : "connected_by"
    users ||--o{ approval_requests : "decided_by"
    organizations ||--o{ audit_logs : "append-only"
    users ||--o{ audit_logs : "actor"

    users { uuid id PK
            text email "unique, case-insensitive" }
    organizations { uuid id PK
                    text slug UK }
    organization_members { uuid organization_id FK
                           uuid user_id FK
                           text role "owner|admin|editor|viewer" }
    projects { uuid id PK
               uuid organization_id FK }
    workflows { uuid id PK
                uuid organization_id FK
                uuid project_id FK }
    workflow_versions { uuid id PK
                        uuid workflow_id FK
                        int version_number
                        jsonb definition }
    workflow_executions { uuid id PK
                          uuid workflow_version_id FK
                          text status
                          text temporal_workflow_id "unique per org"
                          jsonb input }
    execution_steps { uuid id PK
                      uuid execution_id FK
                      text node_id
                      int attempt }
    agent_definitions { uuid id PK
                        jsonb config }
    integration_connections { uuid id PK
                              text provider
                              bytea encrypted_credentials "ciphertext only" }
    approval_requests { uuid id PK
                        text status "pending|approved|rejected|expired"
                        jsonb requested_action }
    audit_logs { uuid id PK
                 text action
                 jsonb details }
```

Every organization-owned table carries `organization_id uuid NOT NULL` with a foreign key to `organizations`.

## Design decisions

- **UUID keys** use the built-in `gen_random_uuid()` (PostgreSQL 13+). **Timestamps** default to `clock_timestamp()` (not `now()`, which is constant within a transaction, so ordering inside one transaction would tie). `updated_at` is maintained by a `BEFORE UPDATE` trigger, so raw SQL updates are covered too.
- **Immutable tables** (`workflow_versions`, `audit_logs`) have only `created_at`. Triggers reject `UPDATE`, `DELETE` and `TRUNCATE` (including `TRUNCATE ... CASCADE`) with SQLSTATE 23001. Foreign keys to them use the default restrict behavior, so a workflow that has versions cannot be deleted; workflows are archived with `archived_at` instead.
- **Tenant integrity in the database:** parents expose `UNIQUE (id, organization_id)` and children reference that pair, e.g. `workflows (project_id, organization_id) -> projects (id, organization_id)`. A child row therefore cannot point at another organization's parent, even through raw SQL. Executions go further: `(workflow_version_id, workflow_id, organization_id)` must match one version row.
- **Tenant isolation in the application:** repositories (`app/repositories/scoped.py`) take an `OrgScope`, filter every query by its organization and take the organization of new rows from it. An `OrgScope` is only issued by `IdentityRepository.open_scope`, which verifies membership, so a client-supplied `organization_id` is never trusted. Passing `organization_id` to `add` or `update` raises `ValueError`.
- **Check constraints** pin enumerations (roles, execution/step/approval/connection statuses, trigger and actor types), `version_number >= 1`, `attempt >= 1`, `finished_at >= started_at`, and a consistent approval decision (pending has no decision, approved/rejected have decider and time, expired has a time only).
- **Credentials:** `integration_connections` has `encrypted_credentials bytea` plus `encryption_key_id`. A test fails if any column name suggests a plaintext secret. The encryption itself is ADR-013.
- **JSONB** holds workflow definitions, execution input/output/error, step details, agent config and audit details. No GIN indexes yet; add them when a query needs them.
- **Constraint names** follow a naming convention and must fit PostgreSQL's 63-character limit; two composite foreign keys use explicit short names.
- **Postgres evaluates CHECK constraints alphabetically**; the approval decision check is named `valid_decision` so an unknown status is reported as a status error.

## Indexes

Beyond primary keys and unique constraints: `ix_organization_members_user_id`, `ix_workflow_executions_org_workflow_created` (organization, workflow, newest first), `ix_workflow_executions_organization_id_status`, partial `uq_approval_requests_pending_execution_node` (one pending approval per execution node), partial `ix_approval_requests_pending_expiry`, `ix_audit_logs_organization_id_created_at`, `ix_audit_logs_organization_id_resource_type_resource_id`, and `uq_users_email_lower`.

## Migrations

Migrations live in `apps/api/migrations/` (Alembic). Revision `0001` creates the whole initial schema, trigger functions included; it is hand-written because triggers and composite keys are not autogenerated. A test compares the ORM models with the migrated database (`compare_metadata`) and fails on drift.

```bash
make db-up        # start Postgres on localhost:5433
make db-migrate   # alembic upgrade head
make db-downgrade # alembic downgrade -1
make db-seed      # idempotent demo data (refuses AGENTFLOW_ENVIRONMENT=production)
make test-db      # database tests on a throwaway database
```

To change the schema: edit the models, write a new revision under `migrations/versions/` (`alembic revision -m "..."`), keep `downgrade()` working, and let the drift and round-trip tests confirm it. Production deployment strategy for migrations is ADR-018.

## Seed data

`app/seed.py` creates a `demo` organization with one user per role (`owner|admin|editor|viewer@agentflow.dev`), a project, a workflow with version 1 and an agent definition. It uses no real credentials.
