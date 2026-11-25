.PHONY: install dev-api dev-web lint format typecheck test build cycles check

install:
	uv sync --all-packages
	pnpm install

dev-api:
	uv run uvicorn app.main:app --app-dir apps/api --reload --port 8000

dev-web:
	pnpm --filter @agentflow/web dev

lint:
	uv run ruff check .
	uv run ruff format --check .
	pnpm lint

format:
	uv run ruff check . --fix
	uv run ruff format .
	pnpm format

typecheck:
	uv run mypy apps/api/app apps/api/tests apps/worker/worker apps/worker/tests
	pnpm typecheck

test:
	uv run pytest
	pnpm test

cycles:
	uv run lint-imports
	pnpm check:cycles

build:
	pnpm build

check: lint typecheck cycles test build
