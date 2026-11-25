# ADR-001: Monorepo and project architecture

- **Status:** Proposed (not implemented)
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

- [ ] Frontend builds successfully.
- [ ] Backend starts successfully.
- [ ] `GET /health` returns HTTP 200.
- [ ] Pytest executes successfully.
- [ ] TypeScript type checking passes.
- [ ] Linting passes (ESLint, Ruff, Prettier check).
- [ ] Every documented development command works.

## Security considerations

- No secrets in repo; `.env` git-ignored.
- Dependencies pinned via lockfiles.

## Implementation notes

_To be completed after implementation._

## Test results

_To be completed after implementation (actual command output summary, not assumptions)._

## Known limitations

_To be completed after implementation._

## Completion record

- Commit hash: _pending_
- Result: _READY / BLOCKED_
