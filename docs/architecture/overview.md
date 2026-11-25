# Architecture overview (ADR-001 scope)

```text
apps/web     Next.js (TS)        -> calls apps/api over HTTP
apps/api     FastAPI             main -> api -> services -> schemas -> core
apps/worker  Temporal worker     (durable execution, ADR-011)
packages/    shared-types, workflow-schema (TypeScript)
```

## Boundaries (enforced by `make cycles`)

- API layers: `app.main` → `app.api` (controllers, DI wiring) → `app.services` (business logic, no HTTP) → `app.schemas` → `app.core`. Upward imports fail `lint-imports`.
- `app` and `worker` never import each other; share contracts through `packages/` or the database.
- Web feature modules live in `apps/web/features/<name>`; no circular imports (`madge`).

## Backend dependency injection

Controllers receive services through FastAPI `Depends`. Wiring lives in `app/api/dependencies.py`; services take their configuration through constructors.
