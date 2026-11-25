#!/bin/sh
# Idempotently create and migrate the Temporal persistence + visibility databases.
set -eu
SCHEMA_ROOT=/etc/temporal/schema/postgresql/v12
for db in temporal temporal_visibility; do
  dir=temporal
  [ "$db" = "temporal_visibility" ] && dir=visibility
  tool="temporal-sql-tool --plugin postgres12 --ep postgres -p 5432 -u $POSTGRES_USER --pw $POSTGRES_PASSWORD --db $db"
  $tool create-database
  $tool setup-schema -v 0.0
  $tool update-schema -d "$SCHEMA_ROOT/$dir/versioned"
done
