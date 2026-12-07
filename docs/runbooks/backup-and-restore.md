# Local backups: `make db-backup` and `make db-restore`

File backups of the compose Postgres, for a development machine or a single-host install. For the production stack's verified backups to S3-compatible storage (manifest, checksums, `prod-db-restore-check`), see [backup-restore.md](backup-restore.md).

## What a backup is

`make db-backup` runs `pg_dump -Fc` (custom format) inside the compose `postgres` service and writes it to `./backups/agentflow-<UTC timestamp>.dump`, for example `backups/agentflow-20261207T020000Z.dump`. The file is written as `.partial` first, checked with `pg_restore --list`, then renamed, so a file with the final name is always a complete, readable dump. Files are created mode `0600`; `backups/` is git-ignored.

What it covers, and what it does not:

- The application database (`POSTGRES_DB`, `agentflow` by default): organizations, members, workflows, executions, memory, stored connections and API keys.
- Not Temporal's own databases (`temporal`, `temporal_visibility`): runs in flight when you restore are not recoverable from this backup. Pass `DB=temporal` to dump one of them separately if you need it.
- Not the encryption keys. Stored API keys and OAuth tokens are encrypted with `AGENTFLOW_ENCRYPTION_KEYS` (in `.env`, or the secrets directory in production). A dump restored without the same keys has unreadable credentials. Back up the keys separately and keep them apart from the dumps.

## Take a backup

```bash
make db-up        # only if the stack is not running
make db-backup    # -> backups/agentflow-<UTC timestamp>.dump
```

Options: `KEEP=14` deletes all but the newest 14 `agentflow-*.dump` files in the directory after a successful backup (other files are never touched), `BACKUP_DIR=/path` writes elsewhere, `DB=<name>` dumps another database in the same Postgres.

Run it from the checkout that started the stack. Compose names the project after the directory, so in a git worktree `make db-backup` would look for a different project; pass `BACKUP_COMPOSE="docker compose -p agentflow -f docker-compose.yml -f docker-compose.dev.yml"` to point at the running one.

## Schedule it

Nothing in the stack schedules backups. Use the host's scheduler, and keep a copy off the machine (another disk, a NAS, cloud storage): a backup on the same disk as the database does not survive the disk.

Suggested schedule: daily at a quiet hour, `KEEP=14` (two weeks of dailies). Add a weekly copy elsewhere if you need longer history.

**cron (Linux, or macOS):** `crontab -e`, then:

```cron
# Daily at 02:00. cron has a minimal PATH: include where docker, make and bash live.
0 2 * * * cd /path/to/agentFlow && PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin make db-backup KEEP=14 >> backups/backup.log 2>&1
```

**launchd (macOS, runs missed jobs after sleep):** save as `~/Library/LaunchAgents/dev.agentflow.db-backup.plist`, then `launchctl load ~/Library/LaunchAgents/dev.agentflow.db-backup.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>dev.agentflow.db-backup</string>
  <key>WorkingDirectory</key><string>/path/to/agentFlow</string>
  <key>ProgramArguments</key>
  <array><string>/usr/bin/make</string><string>db-backup</string><string>KEEP=14</string></array>
  <key>EnvironmentVariables</key>
  <dict><key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string></dict>
  <key>StartCalendarInterval</key>
  <dict><key>Hour</key><integer>2</integer><key>Minute</key><integer>0</integer></dict>
  <key>StandardOutPath</key><string>/path/to/agentFlow/backups/backup.log</string>
  <key>StandardErrorPath</key><string>/path/to/agentFlow/backups/backup.log</string>
</dict>
</plist>
```

Check the log now and then: a failed backup exits non-zero with a `db_backup:` line saying why (stack down, database missing, unreadable dump) and leaves no file behind.

## Test a restore (do this regularly)

A backup you have never restored is a guess. Restore into a scratch database, never over the one you use:

```bash
FILE=backups/agentflow-20261207T020000Z.dump      # the backup to check
pg() { docker compose -f docker-compose.yml -f docker-compose.dev.yml exec -T postgres "$@"; }

pg sh -c 'createdb -U "$POSTGRES_USER" agentflow_restore_check'
make db-restore FILE=$FILE DB=agentflow_restore_check CONFIRM=yes

# Compare a few counts with the live database, and check the migration revision.
for db in agentflow agentflow_restore_check; do
  pg sh -c "psql -U \"\$POSTGRES_USER\" -d $db -At -c \"select '$db', (select version_num from alembic_version), (select count(*) from workflows), (select count(*) from executions)\""
done

pg sh -c 'dropdb -U "$POSTGRES_USER" agentflow_restore_check'
```

The counts can differ by whatever changed since the backup; the revision must match the code you would run against it (otherwise run `make db-migrate` after a real restore).

## Restore after data loss

1. Stop the writers so nothing changes underneath the restore: `docker compose -f docker-compose.yml -f docker-compose.dev.yml stop api worker web`.
2. Optionally take a backup of the current state first (`make db-backup`), so the restore itself can be undone.
3. Restore: `make db-restore FILE=backups/agentflow-<timestamp>.dump CONFIRM=yes`. It runs `pg_restore --clean --if-exists --single-transaction`: tables in the dump replace the current ones, and if anything fails, nothing changes.
4. If the dump is from an older release, run `make db-migrate`.
5. Start the writers again (`make up`), sign in and check recent workflows and executions. Note the data-loss window (time of the backup to time of the incident).

`make db-restore` refuses without `FILE`, and without `CONFIRM=yes`.
