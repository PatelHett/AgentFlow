"""Shared helpers for the database backup and restore scripts (ADR-018).

Everything runs through `docker compose exec` against the compose `postgres` service, so no
Postgres client is needed on the host and the same code serves the dev stack and the production
stack. Select the stack with environment variables:

  AGENTFLOW_COMPOSE_FILES     colon separated compose files (default: docker-compose.yml:docker-compose.dev.yml)
  AGENTFLOW_COMPOSE_PROJECT   compose project name (default: compose's own default)
  AGENTFLOW_COMPOSE_ENV_FILE  --env-file for compose (default: none)
"""

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_FILES = "docker-compose.yml:docker-compose.dev.yml"
BACKUP_PREFIX = "postgres/"
DUMP_SUFFIX = ".dump"
MANIFEST_SUFFIX = ".dump.manifest.json"


def compose_base() -> list[str]:
    cmd = ["docker", "compose"]
    project = os.environ.get("AGENTFLOW_COMPOSE_PROJECT")
    if project:
        cmd += ["-p", project]
    env_file = os.environ.get("AGENTFLOW_COMPOSE_ENV_FILE")
    if env_file:
        cmd += ["--env-file", env_file]
    for name in os.environ.get("AGENTFLOW_COMPOSE_FILES", DEFAULT_FILES).split(":"):
        cmd += ["-f", name]
    return cmd


def postgres_exec(*args: str, stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    """Run a command in the postgres container (no TTY, so binary data passes through)."""
    return subprocess.run(  # noqa: S603
        [*compose_base(), "exec", "-T", "postgres", *args],
        cwd=REPO_ROOT,
        input=stdin,
        capture_output=True,
        check=False,
    )


def psql(database: str, sql: str) -> str:
    """Run SQL as the superuser of the container; returns unaligned, tuples-only output."""
    result = postgres_exec(
        "sh",
        "-c",
        f'psql -U "$POSTGRES_USER" -d {_ident(database)} -v ON_ERROR_STOP=1 -tA -F "|" -c "$0"',
        sql,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode(errors="replace").strip())
    return result.stdout.decode()


def _ident(name: str) -> str:
    if not name.replace("_", "").isalnum():
        raise ValueError(f"unsafe database name {name!r}")
    return name


@dataclass(frozen=True)
class TableFingerprint:
    rows: int
    checksum: str


def application_tables(database: str) -> list[str]:
    out = psql(
        database,
        "select tablename from pg_tables where schemaname = 'public' order by tablename",
    )
    return [line for line in out.splitlines() if line]


def fingerprint_sql(tables: list[str]) -> str:
    """One statement that returns (table, row count, md5 over every row's text, in a fixed order)."""
    parts = [
        f"select '{t}' as t, count(*) as n, "
        f"coalesce(md5(string_agg(x::text, '|' order by x::text)), md5('')) as c from public.\"{t}\" x"
        for t in tables
    ]
    return " union all ".join(parts) + " order by t"


def fingerprint(database: str, tables: list[str] | None = None) -> dict[str, TableFingerprint]:
    names = tables if tables is not None else application_tables(database)
    if not names:
        return {}
    out = psql(database, fingerprint_sql(names))
    result: dict[str, TableFingerprint] = {}
    for line in out.splitlines():
        table, rows, checksum = line.split("|")
        result[table] = TableFingerprint(int(rows), checksum)
    return result


def manifest_to_json(fingerprints: dict[str, TableFingerprint], *, source: str) -> str:
    return json.dumps(
        {
            "source_database": source,
            "tables": {
                t: {"rows": f.rows, "md5": f.checksum} for t, f in sorted(fingerprints.items())
            },
        },
        indent=2,
    )


def manifest_from_json(text: str) -> dict[str, TableFingerprint]:
    tables = json.loads(text)["tables"]
    return {t: TableFingerprint(int(v["rows"]), str(v["md5"])) for t, v in tables.items()}


def compare(
    expected: dict[str, TableFingerprint], actual: dict[str, TableFingerprint]
) -> list[str]:
    """Human-readable differences; empty means the data matches."""
    problems: list[str] = []
    for table in sorted(set(expected) | set(actual)):
        if table not in actual:
            problems.append(f"{table}: missing after restore")
        elif table not in expected:
            problems.append(f"{table}: not in the backup manifest")
        elif expected[table] != actual[table]:
            e, a = expected[table], actual[table]
            problems.append(
                f"{table}: rows {e.rows} -> {a.rows}, checksum {e.checksum} -> {a.checksum}"
            )
    return problems
