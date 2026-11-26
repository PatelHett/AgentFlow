"""Restore a backup into a FRESH database and verify it (ADR-018). Never touches the live database.

    uv run python infrastructure/aws/restore_db.py [--key postgres/<ts>.dump] [--target NAME]
                                                   [--migrate-check] [--keep-target]

1. downloads the newest (or the given) dump and its manifest from the local S3 emulator;
2. creates a new, empty database (default name agentflow_restore_<ts>; refuses to reuse a name);
3. pg_restore into it;
4. recomputes the row count and md5 checksum of every table and compares with the manifest:
   exit code 0 only if every table matches exactly;
5. with --migrate-check, applies the migrations to the copy (downgrade one revision, upgrade to
   head) using the compose `migrate` job, proving the next deployment's migrations on real data;
6. drops the copy unless --keep-target (a restored copy is also how you recover: see
   docs/runbooks/restore-from-backup.md).

Select the stack with AGENTFLOW_COMPOSE_* (see dbtools.py). Local emulator only unless
AGENTFLOW_ALLOW_REAL_AWS=1 (init.require_explicit_target).
"""

import argparse
import datetime as dt
import subprocess
import sys
from urllib.parse import quote

import boto3
from backup_db import database_name
from dbtools import (
    BACKUP_PREFIX,
    DUMP_SUFFIX,
    REPO_ROOT,
    compare,
    compose_base,
    fingerprint,
    manifest_from_json,
    postgres_exec,
    psql,
)
from init import BACKUP_BUCKET, require_explicit_target


def latest_dump_key(s3: object) -> str:
    listing = s3.list_objects_v2(Bucket=BACKUP_BUCKET, Prefix=BACKUP_PREFIX)  # type: ignore[attr-defined]
    keys = sorted(o["Key"] for o in listing.get("Contents", []) if o["Key"].endswith(DUMP_SUFFIX))
    if not keys:
        raise RuntimeError(f"no backups under s3://{BACKUP_BUCKET}/{BACKUP_PREFIX}")
    return str(keys[-1])


def create_fresh_database(name: str) -> None:
    exists = psql("postgres", f"select 1 from pg_database where datname = '{name}'").strip()
    if exists:
        raise RuntimeError(f"database {name} already exists; choose another --target")
    psql("postgres", f'create database "{name}"')


def drop_database(name: str) -> None:
    psql("postgres", f'drop database if exists "{name}" with (force)')


def restore_into(name: str, dump: bytes) -> None:
    result = postgres_exec(
        "sh",
        "-c",
        f'pg_restore -U "$POSTGRES_USER" -d {name} --no-owner --no-privileges --exit-on-error',
        stdin=dump,
    )
    if result.returncode != 0:
        raise RuntimeError("pg_restore failed: " + result.stderr.decode(errors="replace").strip())


def migration_roundtrip(name: str) -> str:
    """downgrade -1 then upgrade head on the copy, through the compose `migrate` job."""
    user_pw = postgres_exec("sh", "-c", 'printf %s "$POSTGRES_USER"').stdout.decode()
    password = _database_password()
    url = f"postgresql+psycopg://{quote(user_pw)}:{quote(password)}@postgres:5432/{name}"
    outputs = []
    for args in (["downgrade", "-1"], ["upgrade", "head"], ["current"]):
        result = subprocess.run(  # noqa: S603
            [
                *compose_base(),
                "run",
                "--rm",
                "--no-deps",
                "-e",
                f"AGENTFLOW_DATABASE_URL={url}",
                "migrate",
                "alembic",
                *args,
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"alembic {' '.join(args)} failed on the copy: {result.stderr.strip()[-400:]}"
            )
        outputs.append(result.stdout)
    return outputs[-1].strip().splitlines()[-1]


def _database_password() -> str:
    result = postgres_exec(
        "sh", "-c", 'cat "$POSTGRES_PASSWORD_FILE" 2>/dev/null || printf %s "$POSTGRES_PASSWORD"'
    )
    return result.stdout.decode().strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--key", help="S3 key of the dump (default: the newest)")
    parser.add_argument("--target", help="name of the new database")
    parser.add_argument("--migrate-check", action="store_true")
    parser.add_argument("--keep-target", action="store_true")
    args = parser.parse_args(argv)
    require_explicit_target()
    s3 = boto3.client("s3")
    try:
        key = args.key or latest_dump_key(s3)
        dump = s3.get_object(Bucket=BACKUP_BUCKET, Key=key)["Body"].read()
        manifest_text = (
            s3.get_object(Bucket=BACKUP_BUCKET, Key=key + ".manifest.json")["Body"].read().decode()
        )
        expected = manifest_from_json(manifest_text)
        live = database_name()
        target = args.target or f"{live}_restore_{dt.datetime.now(dt.UTC):%Y%m%d%H%M%S}"
        if target == live:
            raise RuntimeError("refusing to restore over the live database")
        create_fresh_database(target)
    except RuntimeError as error:
        sys.stderr.write(f"restore failed: {error}\n")
        return 1
    try:
        restore_into(target, dump)
        problems = compare(expected, fingerprint(target))
        if problems:
            sys.stderr.write("restore verification FAILED:\n  " + "\n  ".join(problems) + "\n")
            return 3
        rows = sum(f.rows for f in expected.values())
        print(
            f"Restored {key} into {target}: {len(expected)} tables, {rows} rows, all checksums match"
        )
        if args.migrate_check:
            print(f"Migration round trip on the copy ok: {migration_roundtrip(target)}")
        return 0
    except RuntimeError as error:
        sys.stderr.write(f"restore failed: {error}\n")
        return 1
    finally:
        if not args.keep_target:
            drop_database(target)


if __name__ == "__main__":
    raise SystemExit(main())
