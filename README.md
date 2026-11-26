# AgentFlow

AI-powered workflow automation platform. Built ADR-by-ADR; see [docs/adr](docs/adr/README.md).

Current stage: **ADR-002 – Docker infrastructure** (on top of the ADR-001 monorepo).

## Prerequisites

Node >= 22, pnpm 12, Python >= 3.12, [uv](https://docs.astral.sh/uv/).

## Setup

```bash
cp .env.example .env
make install
```

## Commands

| Command                       | What it does                                                                                    |
| ----------------------------- | ----------------------------------------------------------------------------------------------- |
| `make dev-api`                | FastAPI on :8000 (`GET /health`)                                                                |
| `make dev-web`                | Next.js on :3000                                                                                |
| `make lint`                   | Ruff + ESLint + Prettier checks                                                                 |
| `make format`                 | Auto-format everything                                                                          |
| `make typecheck`              | mypy (strict) + `tsc --noEmit`                                                                  |
| `make cycles`                 | Python layer contracts + circular-import check for TS                                           |
| `make test`                   | Pytest + Vitest                                                                                 |
| `make build`                  | Production build of the web app                                                                 |
| `make up` / `make down`       | Start / stop the full Docker stack (see [infrastructure](docs/architecture/infrastructure.md))  |
| `make reset`                  | Stop the stack and delete its data volumes                                                      |
| `make test-infra`             | Docker config contract + full-stack integration tests                                           |
| `make db-migrate` / `db-seed` | Run Alembic migrations / load demo data (see [database](docs/architecture/database.md))         |
| `make check`                  | All of the above                                                                                |
| `make ci`                     | Every gate in one command: lint, types, imports, tests, build, security scans, prod images      |
| `make up-prod` / `down-prod`  | Hardened production stack on https://localhost:8443 ([security](docs/architecture/security.md)) |

## Layout

```text
apps/web      Next.js frontend (features/ are isolated modules)
apps/api      FastAPI backend (api -> services -> schemas -> core)
apps/worker   Temporal worker package `worker` (workflows/, activities/)
packages/     shared-types, workflow-schema, integrations (connectors, ADR-013), execution-contract (API/worker contract)
docs/         adr/, architecture/, api/
```

Deviations from the blueprint tree: the worker code sits in `apps/worker/worker/` (so the Python package has a non-generic name), and `packages/ui` and Tailwind/shadcn are deferred until the editor ADR needs them.

## Pinned versions

Exact versions are pinned in `package.json` files (`save-exact`), `pyproject.toml` files, and the lockfiles `pnpm-lock.yaml` and `uv.lock`. Notable: TypeScript 5.9.3 (typescript-eslint supports `<6.1`), Next 16.4.6, React 19.3.1, FastAPI 0.120.0, Pydantic 2.12.3.

## Security

No secrets are committed; `.env` is git-ignored. Only `.env.example` is tracked.
