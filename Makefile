.PHONY: schema install dev-api dev-web lint format typecheck test build cycles check \
	env up up-local-llm ollama-pull down reset logs ps up-prod down-prod compose-config test-infra \
	db-up db-migrate db-downgrade db-seed db-reencrypt test-db webhook-send \
	search-up search-down aws-up aws-down aws-init aws-db-backup aws-db-backups db-backup db-restore \
	ci ci-test ci-infra security prod-images prod-env prod-secrets prod-db-backup prod-db-restore-check

COMPOSE_DEV = docker compose -f docker-compose.yml -f docker-compose.dev.yml
PROD_ENV ?= .env.prod
COMPOSE_PROD = docker compose --env-file $(PROD_ENV) -f docker-compose.yml -f docker-compose.prod.yml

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
	uv run mypy apps/api/app apps/api/tests apps/worker/worker apps/worker/tests infrastructure/tests infrastructure/aws apps/api/migrations packages/workflow-schema-py/workflow_schema packages/workflow-schema-py/tests packages/workflow-validation-py/workflow_validation packages/workflow-validation-py/tests packages/workflow-generator/workflow_generator packages/workflow-generator/tests packages/workflow-generator/scripts packages/execution-contract/agentflow_execution packages/execution-contract/tests infrastructure/ops
	# separate run: both apps/api/tests/db and packages/llm/tests have a top-level conftest.py
	uv run mypy packages/llm/src packages/llm/tests packages/agent-runtime/src packages/agent-runtime/tests packages/integrations/src packages/integrations/tests packages/tools/src packages/tools/tests
	pnpm typecheck

# Includes database tests, which need Postgres (started here).
test: db-up
	uv run pytest
	pnpm test

cycles:
	uv run lint-imports
	pnpm check:cycles

build:
	pnpm build

check: lint typecheck cycles test build

# --- Workflow schema (ADR-005): Python models -> JSON Schema -> TypeScript types ---------------
schema:
	uv run python -m workflow_schema.generate
	pnpm --filter @agentflow/workflow-schema gen:types

# --- Docker infrastructure (ADR-002) ---------------------------------------------------------

env:
	@test -f .env || (cp .env.example .env && echo "Created .env from .env.example (dev defaults only)")
	@grep -q '^AWS_ENDPOINT_URL=' .env || ( \
		printf '\n# Local AWS emulator (Moto): dummy values, no AWS account involved\nAWS_ENDPOINT_URL=http://localhost:4566\nAWS_ACCESS_KEY_ID=test\nAWS_SECRET_ACCESS_KEY=test\nAWS_DEFAULT_REGION=us-east-1\nAWS_HOST_PORT=4566\n' >> .env && \
		echo "Added local AWS emulator settings to .env")
	@grep -Eq '^AGENTFLOW_AUTH_SIGNING_KEY=.+' .env || ( \
		sed -i.bak '/^AGENTFLOW_AUTH_SIGNING_KEY=/d' .env && rm -f .env.bak && \
		echo "AGENTFLOW_AUTH_SIGNING_KEY=$$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')" >> .env && \
		echo "Generated a random AGENTFLOW_AUTH_SIGNING_KEY in .env")
	@grep -Eq '^AGENTFLOW_ENCRYPTION_KEYS=.+' .env || ( \
		sed -i.bak '/^AGENTFLOW_ENCRYPTION_KEYS=/d' .env && rm -f .env.bak && \
		echo "AGENTFLOW_ENCRYPTION_KEYS=local-1:$$(python3 -c 'import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())')" >> .env && \
		echo "Generated a random AGENTFLOW_ENCRYPTION_KEYS in .env (encrypts stored API keys; back it up)")

# Starts the whole stack, then applies database migrations (run `make db-seed` for demo data).
up: env
	$(COMPOSE_DEV) up -d --build --wait
	$(MAKE) db-migrate

# Optional local model server (ADR-023): starts Ollama too. The image is fetched when you run
# this; no model is ever downloaded automatically (see `make ollama-pull`).
up-local-llm: env
	$(COMPOSE_DEV) --profile local-llm up -d --build --wait
	$(MAKE) db-migrate

# Explicit, manual model download: make ollama-pull MODEL=llama3.1:8b
ollama-pull:
	@test -n "$(MODEL)" || (echo "usage: make ollama-pull MODEL=<name>" && exit 1)
	$(COMPOSE_DEV) --profile local-llm exec ollama ollama pull $(MODEL)

down:
	$(COMPOSE_DEV) down

# Destroys all local data volumes (postgres, redis).
reset:
	$(COMPOSE_DEV) down -v --remove-orphans

logs:
	$(COMPOSE_DEV) logs -f --tail=100

ps:
	$(COMPOSE_DEV) ps -a

# Opt-in web search (ADR-021): SearXNG on the internal `search` network, no published port.
# Generates SEARXNG_SECRET in .env on first use. `make up` does not start it.
search-up: env
	@grep -Eq '^SEARXNG_SECRET=.+' .env || ( \
		sed -i.bak '/^SEARXNG_SECRET=/d' .env && rm -f .env.bak && \
		echo "SEARXNG_SECRET=$$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')" >> .env && \
		echo "Generated a random SEARXNG_SECRET in .env")
	$(COMPOSE_DEV) --profile search up -d --wait searxng

search-down:
	$(COMPOSE_DEV) --profile search rm -sf searxng

compose-config:
	docker compose --env-file .env.example -f docker-compose.yml -f docker-compose.dev.yml config --quiet
	docker compose --env-file .env.prod.example -f docker-compose.yml -f docker-compose.prod.yml config --quiet

# --- Production stack (ADR-018): everything runs locally under Docker Compose ----------------------
# One command from scratch: creates .env.prod and ./secrets on first use (random secrets, the
# administrator password is written to secrets/admin_password.txt), builds, starts, waits for health.
prod-env:
	@test -f $(PROD_ENV) || (cp .env.prod.example $(PROD_ENV) && echo "Created $(PROD_ENV) from .env.prod.example")

prod-secrets:
	@test -f secrets/postgres_password || uv run python infrastructure/ops/gen_secrets.py

up-prod: prod-env prod-secrets
	$(COMPOSE_PROD) up -d --build --wait

down-prod:
	$(COMPOSE_PROD) down

# Backup / restore verification against the local S3 emulator (make aws-up first). Never real AWS.
PROD_OPS_ENV = AGENTFLOW_COMPOSE_FILES=docker-compose.yml:docker-compose.prod.yml AGENTFLOW_COMPOSE_ENV_FILE=$(PROD_ENV) AWS_ENDPOINT_URL=$${AWS_ENDPOINT_URL:-http://localhost:4566} AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test AWS_DEFAULT_REGION=us-east-1
prod-db-backup:
	$(PROD_OPS_ENV) uv run python infrastructure/aws/backup_db.py

prod-db-restore-check:
	$(PROD_OPS_ENV) uv run python infrastructure/aws/restore_db.py --migrate-check

# Config contract + full-stack integration tests (needs Docker; uses its own project and ports).
test-infra:
	uv run pytest infrastructure/tests

# --- Database (ADR-003) -----------------------------------------------------------------------
# Migrations/seed run on the host against AGENTFLOW_DATABASE_URL from .env (Postgres on :5433).

db-up: env
	$(COMPOSE_DEV) up -d --wait postgres

db-migrate:
	cd apps/api && uv run --env-file ../../.env alembic upgrade head

db-downgrade:
	cd apps/api && uv run --env-file ../../.env alembic downgrade -1

db-seed:
	cd apps/api && uv run --env-file ../../.env python -m app.seed

# Sign and send one webhook delivery to your own API (ADR-028; no external service involved):
#   WEBHOOK_URL=http://localhost:8000/hooks/<public_id> WEBHOOK_SECRET=afwh_... \
#     make webhook-send BODY='{"order_id":"A-1001"}' [KEY=my-idempotency-key]
webhook-send:
	@test -n "$(BODY)" || (echo "usage: WEBHOOK_URL=... WEBHOOK_SECRET=... make webhook-send BODY='{...}' [KEY=...]" && exit 2)
	@./scripts/send-webhook.sh '$(BODY)' $(KEY)

# After adding a new primary AGENTFLOW_ENCRYPTION_KEYS entry: re-seal all integration credentials
# so the old key can be removed (ADR-013).
db-reencrypt:
	cd apps/api && uv run --env-file ../../.env python -m app.reencrypt

# Needs Postgres (make db-up). Creates and drops its own throwaway database.
test-db:
	uv run pytest apps/api/tests/db

# --- Local AWS emulator (Moto, no AWS account needed) ------------------------------------------
# S3, Secrets Manager, SNS and SES on http://localhost:4566. See docs/architecture/aws-local.md.

aws-up: env
	docker compose -f docker-compose.aws.yml up -d --wait
	$(MAKE) aws-init

aws-down:
	docker compose -f docker-compose.aws.yml down -v

aws-init:
	set -a && . ./.env && set +a && uv run python infrastructure/aws/init.py

# Dump the dev Postgres (needs `make db-up`) and upload it to the local S3 bucket.
aws-db-backup:
	set -a && . ./.env && set +a && uv run python infrastructure/aws/backup_db.py

aws-db-backups:
	set -a && . ./.env && set +a && uv run python -c "import boto3; [print(o['LastModified'], o['Size'], o['Key']) for o in boto3.client('s3').list_objects_v2(Bucket='agentflow-backups').get('Contents', [])]"

# --- Local backups (docs/runbooks/backup-and-restore.md) ---------------------------------------
# make db-backup [KEEP=14] [BACKUP_DIR=backups] [DB=<database>]
#   pg_dump -Fc of the compose postgres service -> $(BACKUP_DIR)/agentflow-<UTC timestamp>.dump
# make db-restore FILE=backups/agentflow-<timestamp>.dump CONFIRM=yes [DB=<database>]
#   replaces the database's tables with the dump; refuses without FILE and CONFIRM=yes.
BACKUP_COMPOSE ?= $(COMPOSE_DEV)
BACKUP_DIR ?= backups

db-backup:
	@COMPOSE="$(BACKUP_COMPOSE)" BACKUP_DIR="$(BACKUP_DIR)" DB="$(DB)" KEEP="$(KEEP)" \
		bash infrastructure/ops/db_backup.sh backup

db-restore:
	@COMPOSE="$(BACKUP_COMPOSE)" FILE="$(FILE)" CONFIRM="$(CONFIRM)" DB="$(DB)" \
		bash infrastructure/ops/db_backup.sh restore

# --- Continuous integration (ADR-018): ONE command runs every gate -------------------------------
# `make ci` is what .github/workflows/ci.yml runs and what a developer runs before merging.
# Gates: lint, typecheck, import contracts, tests (own Postgres + Temporal on separate ports),
# web build, security scans, production image build + image scan, and the infrastructure tests.
ci: lint typecheck cycles ci-test build security prod-images ci-infra

CI_COMPOSE = docker compose -p agentflow-ci --env-file .env.example -f docker-compose.yml -f docker-compose.dev.yml
CI_ENV = POSTGRES_HOST_PORT=35433 TEMPORAL_HOST_PORT=37233 REDIS_HOST_PORT=36380 TEMPORAL_UI_HOST_PORT=38233

ci-test:
	@set -e; trap '$(CI_ENV) $(CI_COMPOSE) down -v --remove-orphans' EXIT; \
	$(CI_ENV) $(CI_COMPOSE) up -d --wait postgres temporal; \
	$(CI_ENV) $(CI_COMPOSE) run --rm --no-deps temporal-namespace; \
	export AGENTFLOW_DATABASE_URL=postgresql+psycopg://agentflow:agentflow_dev_only@localhost:35433/agentflow; \
	export AGENTFLOW_TEMPORAL_ADDRESS=localhost:37233; \
	uv run pytest; \
	pnpm test

ci-infra: test-infra

security:
	bash infrastructure/ci/security.sh

# Builds the production images (the same build `make up-prod` uses) and scans them.
prod-images:
	docker compose -p agentflow-ci --env-file .env.prod.example -f docker-compose.yml -f docker-compose.prod.yml build
	bash infrastructure/ci/scan_images.sh
