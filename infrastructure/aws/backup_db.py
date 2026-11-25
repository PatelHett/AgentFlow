"""Back up the dev Postgres into S3 (local emulator by default).

Runs `pg_dump` inside the compose `postgres` container (custom format) and uploads the dump to
s3://agentflow-backups/postgres/<UTC timestamp>.dump. Restore verification is part of ADR-018.
"""

import datetime as dt
import subprocess
import sys
from pathlib import Path

import boto3
from init import BACKUP_BUCKET, ensure_bucket, require_explicit_target

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ["docker", "compose", "-f", "docker-compose.yml", "-f", "docker-compose.dev.yml"]
DUMP = 'pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"'


def main() -> int:
    require_explicit_target()
    result = subprocess.run(  # noqa: S603
        [*COMPOSE, "exec", "-T", "postgres", "sh", "-c", DUMP],
        cwd=REPO_ROOT,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0 or not result.stdout:
        sys.stderr.write(result.stderr.decode(errors="replace"))
        return 1
    ensure_bucket(BACKUP_BUCKET)
    key = f"postgres/{dt.datetime.now(dt.UTC):%Y%m%dT%H%M%SZ}.dump"
    boto3.client("s3").put_object(Bucket=BACKUP_BUCKET, Key=key, Body=result.stdout)
    print(f"Uploaded {len(result.stdout)} bytes to s3://{BACKUP_BUCKET}/{key}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
