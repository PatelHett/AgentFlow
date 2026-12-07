"""`make db-backup` / `make db-restore`: local pg_dump files of the compose Postgres.

The refusal tests need no Docker. The round trip starts its OWN Postgres (project
``agentflow-backup-test``, its own port and volume, removed afterwards): it never reads or writes
the developer's database.
"""

import os
import re
import shutil
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from helpers import DEV, ENV_FILE, REPO_ROOT

DUMP_NAME = re.compile(r"^agentflow-\d{8}T\d{6}Z\.dump$")
PROJECT = "agentflow-backup-test"
COMPOSE = (
    f"docker compose -p {PROJECT} --env-file {ENV_FILE} "
    f"-f {REPO_ROOT / 'docker-compose.yml'} -f {DEV}"
)
# Ports nothing else uses, so the stack under test never collides with a running one.
TEST_PORTS = {
    "POSTGRES_HOST_PORT": "35499",
    "REDIS_HOST_PORT": "36399",
    "TEMPORAL_HOST_PORT": "37299",
    "TEMPORAL_UI_HOST_PORT": "38299",
}


def make(*args: str, compose: str = "false") -> subprocess.CompletedProcess[str]:
    """Run a make target. The default compose command (`false`) fails if anything calls Docker."""
    return subprocess.run(  # noqa: S603
        ["make", "--no-print-directory", *args, f"BACKUP_COMPOSE={compose}"],  # noqa: S607
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=300,
        env={**os.environ, **TEST_PORTS},
        check=False,
    )


def test_backups_directory_is_git_ignored() -> None:
    assert "backups/" in (REPO_ROOT / ".gitignore").read_text().splitlines()


def test_restore_refuses_without_a_file() -> None:
    result = make("db-restore", "CONFIRM=yes")
    assert result.returncode != 0
    assert "FILE=" in result.stderr


def test_restore_refuses_a_missing_file() -> None:
    result = make("db-restore", "FILE=backups/does-not-exist.dump", "CONFIRM=yes")
    assert result.returncode != 0
    assert "not found" in result.stderr


def test_restore_asks_for_confirmation_before_touching_the_database(tmp_path: Path) -> None:
    dump = tmp_path / "agentflow-20260101T000000Z.dump"
    dump.write_bytes(b"PGDMP")
    for confirm in ([], ["CONFIRM=no"], ["CONFIRM=YES please"]):
        result = make("db-restore", f"FILE={dump}", *confirm)
        assert result.returncode != 0
        assert "CONFIRM=yes" in result.stderr
        # Docker was never called: the compose stand-in (`false`) would report a pg failure.
        assert "pg_restore" not in result.stderr


def psql(database: str, sql: str) -> str:
    out = subprocess.run(  # noqa: S603
        [  # noqa: S607
            *COMPOSE.split(),
            "exec",
            "-T",
            "postgres",
            "sh",
            "-c",
            f'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d {database} -At -c "$0"',
            sql,
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, **TEST_PORTS},
    )
    return out.stdout.strip()


@pytest.fixture(scope="module")
def throwaway_postgres() -> Iterator[None]:
    if shutil.which("docker") is None:
        pytest.skip("docker is not installed")
    env = {**os.environ, **TEST_PORTS}
    up = subprocess.run(  # noqa: S603
        [*COMPOSE.split(), "up", "-d", "--wait", "postgres"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        env=env,
        timeout=300,
        check=False,
    )
    if up.returncode != 0:
        pytest.skip(f"cannot start a throwaway postgres: {up.stderr.strip()[-300:]}")
    try:
        yield
    finally:
        subprocess.run(  # noqa: S603
            [*COMPOSE.split(), "down", "-v", "--remove-orphans"],
            cwd=REPO_ROOT,
            capture_output=True,
            env=env,
            timeout=300,
            check=False,
        )


def test_backup_then_restore_into_a_scratch_database(
    throwaway_postgres: None, tmp_path: Path
) -> None:
    source = f"backup_src_{uuid.uuid4().hex[:8]}"
    scratch = f"backup_dst_{uuid.uuid4().hex[:8]}"
    psql("postgres", f"CREATE DATABASE {source}")
    psql("postgres", f"CREATE DATABASE {scratch}")
    psql(source, "CREATE TABLE notes (id int PRIMARY KEY, body text)")
    psql(source, "INSERT INTO notes SELECT g, 'note ' || g FROM generate_series(1, 25) g")

    backup = make("db-backup", f"DB={source}", f"BACKUP_DIR={tmp_path}", compose=COMPOSE)
    assert backup.returncode == 0, backup.stderr
    dumps = list(tmp_path.iterdir())
    assert len(dumps) == 1 and DUMP_NAME.match(dumps[0].name), dumps
    assert dumps[0].read_bytes().startswith(b"PGDMP")  # pg_dump custom format
    assert str(dumps[0].name) in backup.stdout

    restore = make(
        "db-restore", f"FILE={dumps[0]}", f"DB={scratch}", "CONFIRM=yes", compose=COMPOSE
    )
    assert restore.returncode == 0, restore.stderr
    assert psql(scratch, "SELECT count(*), sum(id) FROM notes") == "25|325"

    # Restoring again replaces the tables instead of failing on existing objects.
    psql(scratch, "DELETE FROM notes WHERE id > 5")
    again = make("db-restore", f"FILE={dumps[0]}", f"DB={scratch}", "CONFIRM=yes", compose=COMPOSE)
    assert again.returncode == 0, again.stderr
    assert psql(scratch, "SELECT count(*) FROM notes") == "25"


def test_backup_keeps_only_the_newest_when_asked(throwaway_postgres: None, tmp_path: Path) -> None:
    for old in ("20250101T000000Z", "20250102T000000Z", "20250103T000000Z"):
        (tmp_path / f"agentflow-{old}.dump").write_bytes(b"PGDMP old")
    (tmp_path / "notes.txt").write_text("not a backup: never deleted")

    result = make("db-backup", "DB=postgres", f"BACKUP_DIR={tmp_path}", "KEEP=2", compose=COMPOSE)

    assert result.returncode == 0, result.stderr
    names = sorted(p.name for p in tmp_path.iterdir())
    assert "notes.txt" in names
    dumps = [n for n in names if n.endswith(".dump")]
    assert len(dumps) == 2
    assert "agentflow-20250103T000000Z.dump" in dumps  # the newest old one survives
    assert "agentflow-20250101T000000Z.dump" not in dumps


def test_backup_fails_loudly_when_postgres_is_unreachable(tmp_path: Path) -> None:
    result = make("db-backup", f"BACKUP_DIR={tmp_path}")
    assert result.returncode != 0
    assert "pg_dump failed" in result.stderr
    assert list(tmp_path.iterdir()) == []  # no half-written file left behind
