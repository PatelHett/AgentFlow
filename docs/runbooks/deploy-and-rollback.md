# Deploy, migrations and rollback

"Deploy" means: bring the production Docker Compose stack up (or forward) on the machine that runs it. There is no cloud and no orchestrator; one host, one Compose project. Everything below works with the local Moto S3 emulator for backups; nothing here calls a cloud.

## First deployment (one command)

```bash
make up-prod
```

On first use this creates `.env.prod` (non-secret settings, from `.env.prod.example`) and `./secrets` (random secrets via `infrastructure/ops/gen_secrets.py`; the generated administrator login is in `secrets/admin_password.txt`: sign in once, then delete that file), builds the images, starts everything and waits until every health check passes. The site is `https://localhost:8443` (Caddy internal CA: export the root with `docker compose ... exec proxy cat /data/caddy/pki/authorities/local/root.crt` and trust it, or use `curl --cacert`).

`.env.prod` must set `PUBLIC_ORIGIN` (required; compose refuses to start without it) to the origin users type, `https://<PROXY_SITE_ADDRESS>:<PROXY_HTTPS_PORT>` (omit the port for 443; no trailing slash), e.g. `https://localhost:8443`. The web app's CSRF Origin check compares browser requests against it; if it does not match, logins and writes fail with 403.

Sign in at `/login` with the email and password from `secrets/admin_password.txt`. Create more users by adding `email:hash` lines to `secrets/agentflow_local_users` (`python -m app.services.passwords < password-file` prints a hash) and restarting the `api` service. There is no self-registration: this is the production identity provider until an OIDC provider is wired in (see known limitations).

## Updating to a new version

1. Take and verify a backup (`make prod-db-backup`, then `make prod-db-restore-check`). Do not continue if verification fails.
2. `git pull` / check out the release, then `make up-prod`. Compose rebuilds changed images and recreates changed services. The `migrate` job runs `alembic upgrade head` once and must finish successfully before `api` and `worker` start; if it fails, the new application containers never start and the old ones were already stopped only if their image changed (see Rollback).
3. Check `docker compose ... ps` (all healthy), `GET /health` through the proxy, and the worker log line `worker polling task queue`.

## Migration rules (expand / contract)

The old application version must keep working against the new schema for as long as it can still be running (rollback window), so schema changes ship in two releases:

| Release | Allowed                                                                                                                                      | Forbidden in the same release                                          |
| ------- | -------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------- |
| N       | Expand: add tables, add nullable columns or columns with defaults, add indexes (`CREATE INDEX CONCURRENTLY` for big tables), add enum values | Dropping or renaming anything, tightening constraints on existing data |
| N+1     | Contract: after N has run everywhere and the code no longer reads the old shape: drop columns/tables, add `NOT NULL`, rename                 | Anything the previous release (N) still needs                          |

Every migration also needs a working `downgrade()` (the migration tests exercise upgrade, downgrade and upgrade again), is idempotent per revision (Alembic transaction per migration) and is tried on a copy of production data before release:

```bash
make prod-db-backup && make prod-db-restore-check   # restores into a fresh database, verifies it, then downgrades one revision and upgrades to head on the COPY
```

## Rollback

Choose by what went wrong:

| Situation                                                            | Procedure                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| -------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Bad application release, the migration (if any) was expand-only      | Check out the previous release and start only the application services, skipping the migration job (the old release's `migrate` would fail with `Can't locate revision`, because the database is at a newer revision it does not know): `docker compose --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml up -d --build --no-deps api worker web`. The old code runs on the newer schema (that is what the expand rule guarantees); no data is lost. |
| Bad migration, nothing else wrote to the new schema yet              | With the NEW release's image still present: `docker compose --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml run --rm --no-deps migrate alembic downgrade -1` (once per revision to undo), then check out the previous release and `make up-prod`. A downgrade drops what the migration added: data in it is lost, so use restore-from-backup if that matters.                                                                                      |
| Bad migration or data damage, downgrade impossible or data corrupted | Restore from backup: [backup-restore.md](backup-restore.md). Data written after the backup is lost: record that gap in the incident report.                                                                                                                                                                                                                                                                                                                              |
| New secrets or configuration broke startup                           | The service logs `unsafe production configuration: <variable> <reason>` (never the value). Fix the secret file or `.env.prod`, `make up-prod`.                                                                                                                                                                                                                                                                                                                           |

Workflow executions are durable (Temporal): a rollback that restarts `worker` resumes in-flight executions; nothing needs to be re-submitted.
