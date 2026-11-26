# ADR-018: Production security and deployment

- **Status:** Implemented (pending approval)
- **Phase:** 6 – Product Completion
- **Priority:** Critical
- **Depends on:** ADR-001 to ADR-017
- **Gate:** Previous ADR must be READY with all acceptance tests passing before this one starts.

## Decision

Harden and deploy: production images, CI/CD, secrets management, rate limiting, CORS/security headers, backups, scanning and incident procedures.

## Context

Final gate before production use.

## Alternatives considered

- Manual deploys: rejected.

## Consequences

- + Repeatable, secure releases.
- - Ongoing maintenance of scanning and runbooks.

## Scope (requirements)

- Production Docker images; CI/CD; secrets management.
- Rate limiting; CORS and security headers.
- Backup/recovery; migration deployment strategy.
- Structured observability; dependency vulnerability scanning.
- Incident response and rollback documentation.

## Acceptance tests

- [x] Auth bypass; cross-tenant; CSRF; SSRF; OAuth security; secret leakage; rate limits. (`apps/api/tests/db/test_security_attacks.py`, `apps/api/tests/hardening/*`, `apps/web/app/api/bff-security.test.ts`, `packages/tools/tests/test_ssrf_attack_catalog.py`, live in `infrastructure/tests/test_prod_stack.py`)
- [x] Dependency and container scanning. (`make security`, `make prod-images`: pip-audit, pnpm audit, Gitleaks, Trivy fs and image; all pass, one documented ignore)
- [x] Final: clean build, deployment (`make up-prod` from scratch), backup/restore verified, health checks, worker recovery, end-to-end workflow; production readiness report ([production-readiness](../architecture/production-readiness.md)). All run locally on Docker; nothing was run in a cloud, see known limitations.

## Implementation notes

Adapted to the owner's constraints: no cloud, no real credentials. "Deployment" is the production Docker Compose stack on one machine, "AWS" is only the local Moto emulator (the AWS scripts still refuse to run without `AWS_ENDPOINT_URL` or `AGENTFLOW_ALLOW_REAL_AWS=1`).

1. **Images and stack:** `docker-compose.prod.yml` (overlay) plus pinned (tag and digest) multi-stage Dockerfiles. Non-root, read-only root filesystem with tmpfs, `cap_drop: [ALL]`, `no-new-privileges`, CPU/memory/PID limits, log rotation, health checks, no uv/pip/npm in runtime images, no secrets in images. Caddy (`tls internal`) is the only published port (`127.0.0.1:8443`); data tier on an `internal` network. See [infrastructure](../architecture/infrastructure.md).
2. **CI/CD:** `make ci` runs lint, typecheck, import contracts, tests (own Postgres and Temporal under project `agentflow-ci` on separate ports), web build, security scans, production image build and scan, and the infrastructure tests. `.github/workflows/ci.yml` runs exactly `make ci` (SHA-pinned actions, actionlint-clean; never executed by GitHub).
3. **Secrets:** Docker secrets read through pydantic-settings `secrets_dir` (`AGENTFLOW_SECRETS_DIR`); `infrastructure/ops/gen_secrets.py` creates and rotates them; `.env.prod.example` holds no secrets; production startup refuses missing/weak secrets, dev defaults, the dev auth provider and `*` CORS (API, worker and migrate job). New production identity provider `local` (scrypt-hashed, operator-provisioned users) because the dev provider is disabled. See [secrets](../architecture/secrets.md).
4. **Rate limiting:** in-process sliding window (choice and limits in [security](../architecture/security.md)) on login (per address and per account), refresh, billing webhook, OAuth callback, generation and execution start; 429 + `Retry-After`, one fixed body for every limiter; the BFF passes it through.
5. **CORS and headers:** API middleware (headers, CORS allow-list from settings, body limit) and Next.js headers (CSP etc.); HSTS and TLS at Caddy; BFF CSRF checks extended with `Sec-Fetch-Site`, body size cap, client-address forwarding, trace-id passthrough.
6. **Backup/recovery:** `infrastructure/aws/backup_db.py` (snapshot-consistent dump + checksum manifest + retention), `restore_db.py` (fresh database, verification, optional migration round trip), shared `dbtools.py`. [backup-restore](../runbooks/backup-restore.md).
7. **Migrations:** one-shot `migrate` job before `api` and `worker`; expand/contract rules; rollback by downgrade or restore; tried on a restored copy. [deploy-and-rollback](../runbooks/deploy-and-rollback.md).
8. **Observability:** JSON logs with trace ids for API (access line, error handler) and worker (node lines), redaction by key, text and exact secret values; uvicorn access log off. [observability](../architecture/observability.md).
9. **Scanning:** pinned pip-audit, pnpm audit, Gitleaks, Trivy fs and image; BLOCKED (exit 2) instead of success when a scanner cannot run; ignore policy enforced by a test. 31 Python advisories were fixed by upgrading `fastapi` (Starlette 1.10), `pyjwt`, `cryptography`, `pytest`. [vulnerability-triage](../runbooks/vulnerability-triage.md).
10. **Docs:** runbooks (`docs/runbooks/`), [security](../architecture/security.md), [secrets](../architecture/secrets.md), [production-readiness](../architecture/production-readiness.md).

Shared files touched (minimal): `docker-compose.yml` (password optional in the base), `docker-compose.dev.yml` (restores the "must be set" check), `infrastructure/temporal/start.sh` and `schema-setup.sh` (`POSTGRES_PASSWORD_FILE`), Dockerfiles, `.dockerignore`, `.gitignore`, `Makefile`, `pyproject.toml` (ruff per-file ignores, pytest pin), `packages/integrations/pyproject.toml` and `apps/api/pyproject.toml` (security upgrades), `uv.lock`, `apps/api/app/main.py`, `app/api/{auth,billing,executions,generation,integrations,dependencies}.py`, `app/core/config.py`, `app/services/oidc.py`, `app/seed.py`, `migrations/env.py`, worker `__main__`, `config`, `healthcheck`, `activities/execution.py`, web `next.config.ts`, `lib/server/session.ts`, `app/api/*/route.ts`, `app/login/page.tsx`, existing tests `apps/api/tests/test_settings.py`, `apps/api/tests/db/{billing_helpers,test_authorization_matrix}.py` (httpx2 types), `apps/worker/tests/test_config.py`, `infrastructure/tests/{test_compose_config,test_aws_local}.py`, `infrastructure/aws/backup_db.py`, README, GLOSSARY, ADR index and the architecture docs named above.

## Test results

Final `make ci` on the integration worktree (macOS, Docker Desktop), all green:

- lint: ruff check and format, ESLint, Prettier: clean.
- typecheck: mypy strict, both runs (`make typecheck`): no issues; `tsc`: clean.
- import contracts: 11 kept, 0 broken; `pnpm check:cycles`: clean.
- tests: pytest with Postgres and Temporal: 1009 passed; plain `uv run pytest apps/api -q` with no `AGENTFLOW_*` exported: 477 passed (API) with a `.env` and nothing exported; without any database URL the DB tests error by design; Vitest: 103 (web) + 17 (packages) passed.
- build: Next.js production build OK; production images built from scratch.
- `make security`: pip-audit, pnpm audit, Gitleaks, Trivy fs: no findings; `make prod-images` Trivy image scan: pass (first run found libzstd1 and a vendored Rust crate: patched and ignored with expiry respectively).
- `make test-infra`: 167 passed, including the live production-stack tests (start from scratch, hardening, TLS, headers, end-to-end workflow, worker kill recovery, backup/restore/verify, rate limits).
- Red first: the settings, local provider, HTTP hardening, rate limit, logging, BFF and security suites were written before the code (observed failing), except the OpenAPI-derived attack tests and the SSRF catalogue, which pass against the existing code by design (a mutation of `get_principal` makes four fail).

## Known limitations

Full list in [production-readiness](../architecture/production-readiness.md). Not verifiable here: the GitHub Actions run, real AWS, a real identity provider, Gmail/OpenAI/billing providers, browser trust of the proxy CA, load and capacity, host hardening, a browser (Playwright) run against the production stack, reboot recovery. Known gaps: in-process rate limiter, CSP `'unsafe-inline'`, no MFA/password reset, no Redis password, Temporal databases not backed up, backups on the same host, no log shipping or alerting, one ignored upstream advisory, new dependency majors with no soak time.

## Completion record

- Commit hash: the tip of branch `feature/adr-018-production` (a commit cannot name its own hash; see `git log`)
- Result: READY (see limitations: ready for single-host internal use, not public exposure)
