# Backup, restore and verification

For plain file backups on a development machine or single host (`make db-backup`, `make db-restore`), see [backup-and-restore.md](backup-and-restore.md).

Backups go to S3-compatible storage. In this project that is **only the local Moto emulator** (`docker-compose.aws.yml`, bucket `agentflow-backups`); the scripts refuse to run unless `AWS_ENDPOINT_URL` points at an emulator or `AGENTFLOW_ALLOW_REAL_AWS=1` is set, so a stale `~/.aws` profile can never be used by accident.

## What a backup is

`infrastructure/aws/backup_db.py` writes two objects under `postgres/`:

- `<UTC timestamp>.dump`: `pg_dump -Fc` of the application database;
- `<UTC timestamp>.dump.manifest.json`: row count and md5 checksum of every table, computed **in the same transaction snapshot** as the dump (`pg_export_snapshot` + `pg_dump --snapshot`), so verification is exact even while the application keeps writing.

Retention: after each upload everything but the newest `--keep` backups (default 14, `AGENTFLOW_BACKUP_KEEP`) is deleted, dump and manifest together.

Temporal's own databases (`temporal`, `temporal_visibility`) are in the same Postgres instance but are **not** part of this backup: executions that are in flight at restore time are not recoverable from it; the application's own execution records are. See known limitations in [production-readiness](../architecture/production-readiness.md).

## Run a backup

```bash
make aws-up            # only if the local S3 emulator is not running (own project on :4566)
make prod-db-backup    # PROD_OPS_ENV selects the production compose project
```

Schedule it with the host's cron/launchd calling `make prod-db-backup`; nothing in the stack schedules it for you.

## Verify a backup (do this regularly, and before every release)

```bash
make prod-db-restore-check
```

`infrastructure/aws/restore_db.py` downloads the newest dump and its manifest, creates a **new** database (`<live>_restore_<timestamp>`; it refuses to reuse the live name), runs `pg_restore`, recomputes row counts and checksums for every table and compares them with the manifest. Exit code 0 only if every table matches; 3 if anything differs (the differences are listed); 1 on any other failure. `--migrate-check` also downgrades one revision and upgrades to head on the copy, which is how a release's migrations are proven on real data. The copy is dropped afterwards unless `--keep-target`.

## Restore after data loss

1. Stop writers: `docker compose ... stop api worker web proxy`.
2. Find the backup: `make` does not list them; `aws --endpoint-url http://localhost:4566 s3 ls s3://agentflow-backups/postgres/` (or boto3). Pick the newest one that verifies.
3. Restore into a new database and keep it: `AGENTFLOW_COMPOSE_...= uv run python infrastructure/aws/restore_db.py --key postgres/<ts>.dump --target agentflow_recovered --keep-target` (environment as in the `prod-db-restore-check` target).
4. Switch the application to it: edit the `agentflow_database_url` secret to use database `agentflow_recovered`, then `make up-prod`. (Renaming databases is the alternative: `ALTER DATABASE ... RENAME` while nothing is connected.)
5. Start writers, check health, record the data-loss window (time of the backup to time of the incident) in the incident report.
6. Executions that were running are re-evaluated by Temporal against the restored application state; review any `RUNNING` rows older than the backup.

## Not covered

Off-host copies: the emulator's data lives in a Docker volume on the same machine, so losing the machine loses the backups. Copying the dump files off the machine (external disk) is the operator's job; this is stated, not solved, here.
