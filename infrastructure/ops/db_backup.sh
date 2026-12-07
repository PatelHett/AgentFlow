#!/usr/bin/env bash
# Local database backups (docs/runbooks/backup-and-restore.md).
#
#   db_backup.sh backup    pg_dump (custom format) of the compose postgres service into
#                          $BACKUP_DIR/agentflow-<UTC timestamp>.dump; with KEEP=N, then deletes all
#                          but the newest N such files in that directory.
#   db_backup.sh restore   pg_restore $FILE into the database, replacing its tables. Refuses unless
#                          CONFIRM=yes.
#
# Environment: COMPOSE (the docker compose command, word-split; set by the Makefile), BACKUP_DIR
# (default backups), DB (default: the container's POSTGRES_DB), FILE, CONFIRM, KEEP.
set -euo pipefail

COMPOSE=${COMPOSE:-docker compose -f docker-compose.yml -f docker-compose.dev.yml}
BACKUP_DIR=${BACKUP_DIR:-backups}
DB=${DB:-}

die() {
  echo "db_backup: $*" >&2
  exit 1
}

# Runs a shell snippet in the postgres container, as its superuser, with TARGET_DB set.
in_postgres() {
  # shellcheck disable=SC2086 # COMPOSE is a command line on purpose
  $COMPOSE exec -T -e "TARGET_DB=$DB" postgres sh -c "$1"
}

backup() {
  mkdir -p "$BACKUP_DIR"
  local stamp out partial
  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  out="$BACKUP_DIR/agentflow-$stamp.dump"
  partial="$out.partial"
  [ -e "$out" ] && die "$out already exists; wait a second and run again"
  umask 077 # a dump holds every row of the database
  trap 'rm -f "$partial"' EXIT
  if ! in_postgres 'pg_dump -U "$POSTGRES_USER" -Fc -d "${TARGET_DB:-$POSTGRES_DB}"' >"$partial"; then
    die "pg_dump failed. Is the postgres service up (make db-up) and does the database exist?"
  fi
  [ -s "$partial" ] || die "pg_dump wrote nothing"
  # A dump pg_restore cannot list is not a backup.
  in_postgres 'pg_restore --list >/dev/null' <"$partial" || die "the dump is unreadable"
  mv "$partial" "$out"
  trap - EXIT
  echo "Backup written: $out ($(wc -c <"$out" | tr -d ' ') bytes)"

  if [ -n "${KEEP:-}" ]; then
    [[ "$KEEP" =~ ^[1-9][0-9]*$ ]] || die "KEEP must be a positive number"
    # Timestamps in the names sort chronologically; only our own dump files are ever deleted.
    local old
    while IFS= read -r old; do
      rm -f -- "$old"
      echo "Deleted old backup: $old"
    done < <(find "$BACKUP_DIR" -maxdepth 1 -type f -name 'agentflow-*Z.dump' | sort -r | tail -n "+$((KEEP + 1))")
  fi
}

restore() {
  local file=${FILE:-}
  [ -n "$file" ] || die "usage: make db-restore FILE=backups/agentflow-<timestamp>.dump CONFIRM=yes [DB=<database>]"
  [ -f "$file" ] || die "$file: not found"
  if [ "${CONFIRM:-}" != "yes" ]; then
    die "this replaces every table in database '${DB:-\$POSTGRES_DB (the application database)}' with the contents of $file.
Stop the api and worker first. Run again with CONFIRM=yes to proceed.
To test a backup without touching your data, restore into a scratch database (DB=...): see docs/runbooks/backup-and-restore.md."
  fi
  if ! in_postgres 'pg_restore -U "$POSTGRES_USER" -d "${TARGET_DB:-$POSTGRES_DB}" --clean --if-exists --no-owner --single-transaction --exit-on-error' <"$file"; then
    die "pg_restore failed; nothing was changed (the restore runs in one transaction)"
  fi
  echo "Restored $file into ${DB:-the application database}."
}

case "${1:-}" in
  backup) backup ;;
  restore) restore ;;
  *) die "usage: $0 backup|restore" ;;
esac
