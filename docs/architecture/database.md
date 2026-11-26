# Database architecture (ADR-003)

PostgreSQL is the source of truth (SQLAlchemy 2.0, Alembic, psycopg 3, sync). Redis is for caching and transient coordination only and holds no authoritative data.

## ER diagram

```mermaid
erDiagram
    users ||--o{ organization_members : "joins"
    organizations ||--o{ organization_members : "has"
    organizations ||--o{ projects : "owns"
    organizations ||--o{ workflows : "owns"
    organizations ||--o{ workflow_versions : "owns"
    organizations ||--o{ workflow_executions : "owns"
    organizations ||--o{ execution_steps : "owns"
    organizations ||--o{ agent_definitions : "owns"
    agent_definitions ||--o{ agent_versions : "publishes (immutable)"
    organizations ||--o{ integration_connections : "owns"
    organizations ||--o{ approval_requests : "owns"
    organizations ||--o{ audit_logs : "owns"
    projects ||--o{ workflows : "contains"
    workflows ||--o{ workflow_versions : "snapshots (immutable)"
    workflows ||--o{ workflow_executions : "runs"
    workflow_versions ||--o{ workflow_executions : "executes"
    workflow_executions ||--o{ execution_steps : "records"
    workflow_executions ||--o{ approval_requests : "pauses for"
    users |o--o{ workflows : "created_by"
    users |o--o{ workflow_versions : "created_by"
    users |o--o{ workflow_executions : "created_by"
    users |o--o{ agent_definitions : "created_by"
    users ||--o{ integration_connections : "connected_by"
    users |o--o{ approval_requests : "decided_by"
    users |o--o{ audit_logs : "actor"

    users {
        uuid id PK
        text email "unique, case-insensitive"
        text display_name
    }
    organizations {
        uuid id PK
        text name
        text slug UK
    }
    organization_members {
        uuid id PK
        uuid organization_id FK "unique with user_id"
        uuid user_id FK
        text role "owner|admin|editor|viewer"
    }
    projects {
        uuid id PK
        uuid organization_id FK
        text name "unique per org"
    }
    workflows {
        uuid id PK
        uuid organization_id FK
        uuid project_id FK "composite with organization_id"
        uuid created_by_id FK
        timestamptz archived_at
    }
    workflow_versions {
        uuid id PK
        uuid organization_id FK
        uuid workflow_id FK "composite with organization_id"
        int version_number "unique per workflow, >= 1"
        jsonb definition
        uuid created_by_id FK
    }
    workflow_executions {
        uuid id PK
        uuid organization_id FK
        uuid workflow_id FK "composite with organization_id"
        uuid workflow_version_id FK "composite with workflow_id and organization_id"
        text status
        text trigger_type
        text temporal_workflow_id "unique per org"
        jsonb input
        jsonb output
        jsonb error
        uuid created_by_id FK
    }
    execution_steps {
        uuid id PK
        uuid organization_id FK
        uuid execution_id FK "composite with organization_id"
        text node_id
        int attempt "unique with execution_id and node_id"
        text status
        jsonb details
    }
    agent_definitions {
        uuid id PK
        uuid organization_id FK
        text name "unique per org"
        jsonb config "the editable Draft (ADR-020)"
        int revision "Draft optimistic concurrency"
        text status "active|archived"
        uuid created_by_id FK
    }
    agent_versions {
        uuid id PK
        uuid organization_id FK
        uuid agent_id FK "composite with organization_id"
        int version "unique per agent"
        jsonb config "immutable snapshot"
        uuid published_by_id FK
        text change_note
    }
    integration_connections {
        uuid id PK
        uuid organization_id FK
        uuid connected_by_id FK
        text provider
        text external_account_id
        text status
        bytea encrypted_credentials "ciphertext only"
        text encryption_key_id
    }
    approval_requests {
        uuid id PK
        uuid organization_id FK
        uuid execution_id FK "composite with organization_id"
        text node_id
        text status "pending|approved|rejected|expired"
        jsonb requested_action
        uuid decided_by_id FK
    }
    audit_logs {
        uuid id PK
        uuid organization_id FK
        uuid actor_user_id FK
        text actor_type
        text action
        text resource_type
        uuid resource_id
        jsonb details
    }
```

Every organization-owned table carries `organization_id uuid NOT NULL` with a foreign key to `organizations` (a test enforces this). `created_at` and `updated_at` are on every mutable table; the immutable tables have `created_at` only. `agent_versions` (ADR-020) is immutable; `workflow_executions` rows with `trigger_type = 'playground'` have an `agent_id` and no workflow (see `agents.md`). Columns shown are the important ones, not every column.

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

## Deliberate deviations and known gaps

- **No ORM `relationship()`s.** Relationships are expressed as foreign keys and queried explicitly through repositories, which keeps every access organization-scoped and avoids implicit lazy loads that bypass the scope.
- **`OrgScope` is a convention, not a capability.** It is a plain frozen dataclass; the rule "obtain it via `IdentityRepository.open_scope`" is enforced by code review and tests, not by the type system. HTTP-level enforcement is ADR-004 (see `auth.md`): the scope is derived from the authenticated principal.
- **Roles are enforced in the services (ADR-004), not in the repositories**: a repository given a viewer scope can still write. Services call `require(scope, permission)` first.
- **User references** (`created_by_id`, `decided_by_id`, `connected_by_id`) point at global users and are not checked for membership of the organization at the database level.

## Indexes

Beyond primary keys and unique constraints: `ix_organization_members_user_id`, `ix_workflow_executions_org_workflow_created` (organization, workflow, newest first), `ix_workflow_executions_organization_id_status`, partial `uq_approval_requests_pending_execution_node` (one pending approval per execution node), partial `ix_approval_requests_pending_expiry`, `ix_audit_logs_organization_id_created_at`, `ix_audit_logs_organization_id_resource_type_resource_id`, and `uq_users_email_lower`.

## Migrations

Migrations live in `apps/api/migrations/` (Alembic). Revision `0001` creates the whole initial schema, trigger functions included; it is hand-written because triggers and composite keys are not autogenerated. A test compares the ORM models with the migrated database (`compare_metadata`) and fails on drift.

```bash
make db-up        # start Postgres on localhost:5433
make db-migrate   # alembic upgrade head
make db-downgrade # alembic downgrade -1
make db-seed      # idempotent demo data (refuses any environment except development)
make test-db      # database tests on a throwaway database
```

To change the schema: edit the models, write a new revision under `migrations/versions/` (`alembic revision -m "..."`), keep `downgrade()` working, and let the drift and round-trip tests confirm it. Production deployment: a one-shot `migrate` job runs `alembic upgrade head` before the API and worker start, schema changes follow expand/contract, and rollback is downgrade or restore-from-backup; see [deploy-and-rollback](../runbooks/deploy-and-rollback.md) and [backup-restore](../runbooks/backup-restore.md).

## Tool registry tables (ADR-012, revision 0004)

- `organization_tool_grants` (organization-owned): `tool_name`, `granted_by_id`; unique `(organization_id, tool_name)` and `(id, organization_id)`; `updated_at` trigger. A tool without a row is denied to the organization.
- `tool_idempotency_records` (organization-owned, `created_at` only): `tool_name`, `idempotency_key`, `request_hash`, `result`; unique `(organization_id, tool_name, idempotency_key)`. Written by the worker with `ON CONFLICT DO NOTHING`.
- Tool invocations use the existing append-only `audit_logs` table.

## Bundles and Templates (ADR-030, ADR-029, revision 0016)

- `workflow_imports` (organization-owned, `created_at` only): `workflow_id` (unique, composite FK), `imported_by_id`, `bundle_hash`, `bundle_schema_version`, `definition` (the Bundle graph with `agent_key` placeholders), `agent_ids` (key to new Agent id), `workflow_version_id` and `finished_at` (set together, CHECK). Index on `(organization_id, created_at)` for the hourly import limit.
- `workflow_templates` (organization-owned): `name` (unique per organization), `description`, `bundle` JSONB, source Workflow Version (composite FK), `created_by_id`, `published_at`, `created_at`. A trigger (`workflow_templates_guard_update`) rejects any update except `published_at`.
- `agent_definitions.imported_unreviewed` (boolean, default false) and `source` (`built-in`, `template:<id>`, `import`); `workflows.origin` JSONB (where a clone or import came from; not part of the immutable definition).
- Downgrade drops the three additions and both tables.

## Seed data

`app/seed.py` creates a `demo` organization with one user per role (`owner|admin|editor|viewer@agentflow.dev`), a project, a workflow with version 1 and an agent definition. It uses no real credentials.

## Authentication tables (ADR-004, revision 0002)

- `auth_sessions` (user-level, like `users`; no `organization_id`): `user_id`, `refresh_token_hash` (unique SHA-256 hex, never the token), `expires_at`, `revoked_at`, timestamps with the `updated_at` trigger.
- `auth_rotated_refresh_tokens` (revision `0009_rotated_refresh_tokens`; `token_hash` PK, `session_id` FK with cascade): hashes of refresh tokens that were rotated away; presenting one means reuse and revokes the session. `oauth_states` gains `browser_binding_hash` (SHA-256 of the cookie nonce that binds a flow to its browser, ADR-013).
- `organization_invitations` (organization-owned, `organization_id NOT NULL` FK, indexed): `email`, `role` (admin|editor|viewer only), `token_hash` (unique), `invited_by_id`, `expires_at`, `accepted_at`/`accepted_by_id` (checked to be set together), `revoked_at`. A partial unique index allows one open invitation per organization and email.
- Columns holding one-way hashes end in `_hash`; the no-plaintext-credential test allows that suffix.

## Memory tables (ADR-026, revision 0014)

- `memory_entries`: `organization_id`, `scope` (`session` | `persistent`), `user_id` (composite FK `(organization_id, user_id)` to `organization_members`, `ON DELETE CASCADE`: a removed member's user-scoped entries go with them), `execution_id` (composite FK `(execution_id, organization_id)` to `workflow_executions`, `ON DELETE CASCADE`), `namespace` (1-64) and `key` (1-128) restricted to `A-Za-z0-9._:/-`, `value` (1-8192 bytes), `provenance` JSONB, `expires_at` (required for persistent entries), timestamps and the `updated_at` trigger. `UNIQUE (id, organization_id)`. CHECK `scope_shape`: session implies an Execution and no user; persistent implies no Execution and an expiry.
- Unique keys are three partial indexes (session per Execution; persistent per member; persistent organization-wide). This replaces the ADR's single `COALESCE(user_id, nil-uuid)` expression index with an equivalent pair that needs no expression. `(organization_id, expires_at)` serves the sweep.
- `organization_memory_settings`: one row per organization (`memory_enabled`, default false, `retention_days` 1-365, default 90, `updated_by_id`). No row means defaults, so memory is opt-in.
- Not immutable: entries are replaced and deleted by design; the audit trail (without values) is in `audit_logs`.
