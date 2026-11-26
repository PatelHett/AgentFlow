"""Back up the compose Postgres into S3 (local Moto emulator by default) with retention (ADR-018).

    uv run python infrastructure/aws/backup_db.py [--keep N]

Uploads, under s3://agentflow-backups/postgres/:
  <UTC timestamp>.dump                  pg_dump custom format of the application database
  <UTC timestamp>.dump.manifest.json    row count and md5 of every table, taken in the SAME
                                        transaction snapshot as the dump, so a restore can be
                                        verified exactly even while the application writes.
Then deletes everything but the newest ``--keep`` backups (default 14, env AGENTFLOW_BACKUP_KEEP).

Select the stack with AGENTFLOW_COMPOSE_* (see dbtools.py). The AWS guard in init.py applies:
without AWS_ENDPOINT_URL (the local emulator) or AGENTFLOW_ALLOW_REAL_AWS=1 this refuses to run.
"""

import argparse
import datetime as dt
import os
import subprocess
import sys
from typing import Any

import boto3
from dbtools import (
    BACKUP_PREFIX,
    DUMP_SUFFIX,
    REPO_ROOT,
    TableFingerprint,
    application_tables,
    compose_base,
    fingerprint_sql,
    manifest_to_json,
    postgres_exec,
)
from init import BACKUP_BUCKET, ensure_bucket, require_explicit_target

DEFAULT_KEEP = 14


def database_name() -> str:
    out = postgres_exec("sh", "-c", 'printf %s "$POSTGRES_DB"')
    name = out.stdout.decode().strip()
    if out.returncode != 0 or not name:
        raise RuntimeError("cannot read POSTGRES_DB from the postgres container; is the stack up?")
    return name


def snapshot_dump_and_manifest(database: str) -> tuple[bytes, str]:
    """pg_dump plus the table fingerprints, both from one exported transaction snapshot."""
    tables = application_tables(database)
    session = subprocess.Popen(  # noqa: S603
        [
            *compose_base(),
            "exec",
            "-T",
            "postgres",
            "sh",
            "-c",
            f'psql -U "$POSTGRES_USER" -d {database} -v ON_ERROR_STOP=1 -tA -F "|"',
        ],
        cwd=REPO_ROOT,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert session.stdin is not None and session.stdout is not None  # noqa: S101
    try:
        session.stdin.write(
            "BEGIN ISOLATION LEVEL REPEATABLE READ;\nSELECT pg_export_snapshot();\n"
        )
        session.stdin.flush()
        snapshot = ""
        while not snapshot:
            line = session.stdout.readline()
            if not line:
                raise RuntimeError(
                    f"psql ended before exporting a snapshot: {session.stderr and session.stderr.read()}"
                )
            line = line.strip()
            if line and line != "BEGIN":
                snapshot = line
        dump = postgres_exec(
            "sh",
            "-c",
            f'pg_dump -U "$POSTGRES_USER" -Fc --snapshot={snapshot} {database}',
        )
        if dump.returncode != 0 or not dump.stdout:
            raise RuntimeError(dump.stderr.decode(errors="replace"))
        session.stdin.write(fingerprint_sql(tables) + ";\nCOMMIT;\n")
        session.stdin.close()
        rows = [ln for ln in session.stdout.read().splitlines() if ln.count("|") == 2]
    finally:
        if session.poll() is None:
            session.kill()
        session.wait()
    fingerprints = {}
    for row in rows:
        table, count, checksum = row.split("|")
        fingerprints[table] = TableFingerprint(int(count), checksum)
    return dump.stdout, manifest_to_json(fingerprints, source=database)


def apply_retention(s3: Any, keep: int) -> list[str]:  # noqa: ANN401
    """Delete all but the newest ``keep`` backups (dump and manifest together). Returns the keys."""
    listing = s3.list_objects_v2(Bucket=BACKUP_BUCKET, Prefix=BACKUP_PREFIX)
    dumps = sorted(o["Key"] for o in listing.get("Contents", []) if o["Key"].endswith(DUMP_SUFFIX))
    doomed: list[str] = []
    for key in dumps[: max(0, len(dumps) - keep)]:
        doomed += [key, key + ".manifest.json"]
    for key in doomed:
        s3.delete_object(Bucket=BACKUP_BUCKET, Key=key)
    return doomed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument(
        "--keep", type=int, default=int(os.environ.get("AGENTFLOW_BACKUP_KEEP", DEFAULT_KEEP))
    )
    args = parser.parse_args(argv)
    if args.keep < 1:
        sys.stderr.write("--keep must be at least 1\n")
        return 2
    require_explicit_target()
    try:
        database = database_name()
        dump, manifest = snapshot_dump_and_manifest(database)
    except RuntimeError as error:
        sys.stderr.write(f"backup failed: {error}\n")
        return 1
    ensure_bucket(BACKUP_BUCKET)
    s3 = boto3.client("s3")
    stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%S%fZ")
    key = f"{BACKUP_PREFIX}{stamp}{DUMP_SUFFIX}"
    s3.put_object(Bucket=BACKUP_BUCKET, Key=key, Body=dump)
    s3.put_object(Bucket=BACKUP_BUCKET, Key=f"{key}.manifest.json", Body=manifest.encode())
    removed = apply_retention(s3, args.keep)
    print(f"Uploaded {len(dump)} bytes to s3://{BACKUP_BUCKET}/{key}")
    if removed:
        print(f"Retention (keep {args.keep}): removed {len(removed) // 2} old backup(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
