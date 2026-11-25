# ADR-001: Monorepo and project architecture

- **Status:** Implemented (pending approval)
- **Phase:** 1 – Foundation
- **Priority:** Critical
- **Depends on:** None
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Use a single monorepo with separately deployable `apps/web` (Next.js + TypeScript), `apps/api` (FastAPI), `apps/worker` (Temporal worker), and shared `packages/` (workflow-schema, shared-types, ui).

## Context

AgentFlow has a web UI, an HTTP API and a durable-execution worker that share contracts (the workflow graph schema). Keeping them in one repository lets contract changes land atomically while deployables stay independent.

## Alternatives considered

- Polyrepo: rejected, cross-repo contract changes are slow and error-prone.
- Single Next.js full-stack app: rejected, Python is required for LangGraph/Temporal workers.
- Nx/Turborepo from day one: deferred, add only if build times justify it.

## Consequences

- + Atomic cross-package changes, one CI.
- + Clear module boundaries enforced by tooling.
- - Two language toolchains (pnpm and uv) to maintain.

## Scope (requirements)

- Monorepo with Next.js (strict TS), FastAPI, Temporal worker, workflow-schema and shared-types packages.
- Strict TypeScript, Python type checking (mypy/pyright), ESLint, Prettier, Ruff, Pytest.
- Environment configuration via `.env.example`; no secrets committed.
- Defined module boundaries; no circular dependencies (enforced by a lint rule/check).
- Business logic separated from HTTP controllers; dependency injection in the backend.
- Frontend feature modules isolated under `features/`.
- Health-check endpoints on the API.
- Developer documentation and scripts for lint, format and test.
- Pin and document dependency versions.

## Acceptance tests

- [x] Frontend builds successfully.
- [x] Backend starts successfully.
- [x] `GET /health` returns HTTP 200.
- [x] Pytest executes successfully.
- [x] TypeScript type checking passes.
- [x] Linting passes (ESLint, Ruff, Prettier check).
- [x] Every documented development command works.

## Security considerations

- No secrets in repo; `.env` git-ignored.
- Dependencies pinned via lockfiles.

## Implementation notes

- Python: uv workspace (`apps/api`, `apps/worker`); Ruff, mypy strict, pytest; import-linter enforces API layering and api/worker isolation.
- TypeScript: pnpm workspace (`apps/web`, `packages/shared-types`, `packages/workflow-schema`); strict tsconfig, typescript-eslint strict-type-checked, Prettier, madge for cycles, Vitest.
- API: `create_app()` factory; `/health` served by `HealthService` injected through `Depends`; settings via `AGENTFLOW_*` env (pydantic-settings).
- Worker code lives in `apps/worker/worker/` (deviation from blueprint tree). `packages/ui`, Tailwind and shadcn are deferred.
- TypeScript pinned to 5.9.3 because typescript-eslint supports `<6.1`.
- TDD seams agreed with the user: API `/health`, API settings from env, web health component, circular-dependency check.

## Test results

`make check` (ruff, ruff format, ESLint, Prettier, mypy, tsc, lint-imports, madge, pytest, vitest, next build) passes.

- Pytest: 8 passed (health, settings x4, architecture contracts, worker config x2).
- Vitest: 2 passed.
- Real `uvicorn` start: `GET /health` returned `HTTP 200` with `{"status":"ok",...}`.
- Boundary check proven red by temporarily adding an upward import (`services` -> `api`): contract reported BROKEN, then reverted.

## Known limitations

- Next.js page was build-verified and its component unit-tested, but not browser-tested (Playwright arrives in ADR-006).
- `madge` cycle check is a CLI gate, not covered by an automated negative test.
- No CI pipeline yet (ADR-018); Docker is ADR-002.
- One upstream DeprecationWarning from Starlette's TestClient.

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
