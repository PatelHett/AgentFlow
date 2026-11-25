#!/bin/sh
# Idempotently create and migrate the Temporal persistence + visibility databases.
# Credentials go through SQL_* environment variables so they never appear in the process list.
set -eu
export SQL_PLUGIN=postgres12 SQL_HOST=postgres SQL_PORT=5432
export SQL_USER="$POSTGRES_USER" SQL_PASSWORD="$POSTGRES_PASSWORD"
SCHEMA_ROOT=/etc/temporal/schema/postgresql/v12

migrate() { # <database> <schema dir name>
  temporal-sql-tool --db "$1" create-database
  temporal-sql-tool --db "$1" setup-schema -v 0.0
  temporal-sql-tool --db "$1" update-schema -d "$SCHEMA_ROOT/$2/versioned"
}

migrate temporal temporal
migrate temporal_visibility visibility
