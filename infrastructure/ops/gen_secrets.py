"""Create and rotate the production secret files (ADR-018). Standard library only.

    python infrastructure/ops/gen_secrets.py [--dir secrets] [--admin-email ops@example.org]
    python infrastructure/ops/gen_secrets.py --rotate signing-key|webhook-secret|encryption-key|admin-password

Writes one file per Docker secret into the directory (mode 0700) with random values from
``secrets``; existing files are never overwritten except by ``--rotate``. Nothing is printed
except file names, with one exception: the generated administrator password is written to
``<dir>/admin_password.txt`` (not mounted into any container; delete it after the first login).
Rotation procedure: docs/runbooks/rotate-secrets.md.
"""

import argparse
import base64
import importlib.util
import secrets
import stat
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PASSWORDS = REPO_ROOT / "apps" / "api" / "app" / "services" / "passwords.py"

DB_PASSWORD = "postgres_password"  # noqa: S105 - file name, not a value
DB_URL = "agentflow_database_url"
SIGNING_KEY = "agentflow_auth_signing_key"
LOCAL_USERS = "agentflow_local_users"
WEBHOOK_SECRET = "agentflow_billing_webhook_secret"  # noqa: S105
ENCRYPTION_KEYS = "agentflow_encryption_keys"
ADMIN_PASSWORD_FILE = "admin_password.txt"  # noqa: S105
ALL_SECRET_FILES = [
    DB_PASSWORD,
    DB_URL,
    SIGNING_KEY,
    LOCAL_USERS,
    WEBHOOK_SECRET,
    ENCRYPTION_KEYS,
]


def hash_password(password: str) -> str:
    """scrypt hash in the API's own format (loaded from the API source: one implementation)."""
    spec = importlib.util.spec_from_file_location("agentflow_passwords", PASSWORDS)
    assert spec is not None and spec.loader is not None  # noqa: S101
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return str(module.hash_password(password))


def random_secret(nbytes: int = 48) -> str:
    return secrets.token_urlsafe(nbytes)


def fernet_key() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()


def write_secret(directory: Path, name: str, value: str, *, overwrite: bool = False) -> bool:
    path = directory / name
    if path.exists() and not overwrite:
        return False
    path.write_text(value + "\n")
    # Readable by the container user (the bind-mounted file keeps its host mode); the directory
    # (0700) is what keeps other host users out.
    path.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
    return True


def create_all(directory: Path, *, db_user: str, db_name: str, admin_email: str) -> list[str]:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory.chmod(0o700)
    created: list[str] = []
    password = random_secret(32)
    if write_secret(directory, DB_PASSWORD, password):
        created.append(DB_PASSWORD)
        url = f"postgresql+psycopg://{db_user}:{password}@postgres:5432/{db_name}"
        write_secret(directory, DB_URL, url, overwrite=True)
        created.append(DB_URL)
    if write_secret(directory, SIGNING_KEY, random_secret(48)):
        created.append(SIGNING_KEY)
    if write_secret(directory, WEBHOOK_SECRET, random_secret(48)):
        created.append(WEBHOOK_SECRET)
    if write_secret(directory, ENCRYPTION_KEYS, f"k1:{fernet_key()}"):
        created.append(ENCRYPTION_KEYS)
    if not (directory / LOCAL_USERS).exists():
        admin_password = random_secret(18)
        write_secret(directory, LOCAL_USERS, f"{admin_email}:{hash_password(admin_password)}")
        admin_file = directory / ADMIN_PASSWORD_FILE
        admin_file.write_text(f"{admin_email}\n{admin_password}\n")
        admin_file.chmod(0o600)
        created += [LOCAL_USERS, ADMIN_PASSWORD_FILE]
    return created


def rotate(directory: Path, what: str, admin_email: str) -> str:
    if what == "signing-key":
        write_secret(directory, SIGNING_KEY, random_secret(48), overwrite=True)
        return f"{SIGNING_KEY}: new key; all sessions are invalidated, restart api"
    if what == "webhook-secret":
        write_secret(directory, WEBHOOK_SECRET, random_secret(48), overwrite=True)
        return f"{WEBHOOK_SECRET}: new secret; update the billing provider, restart api"
    if what == "encryption-key":
        current = (directory / ENCRYPTION_KEYS).read_text().strip()
        numbers = [int(k.split(":", 1)[0][1:]) for k in current.split(",") if k[:1] == "k"]
        new = f"k{max(numbers, default=0) + 1}:{fernet_key()}"
        write_secret(directory, ENCRYPTION_KEYS, f"{new},{current}", overwrite=True)
        return f"{ENCRYPTION_KEYS}: new first key added, old keys kept for decryption; restart api and worker"
    if what == "admin-password":
        existing = (directory / LOCAL_USERS).read_text().split(":", 1)[0].strip()
        admin_email = existing or admin_email
        password = random_secret(18)
        write_secret(
            directory, LOCAL_USERS, f"{admin_email}:{hash_password(password)}", overwrite=True
        )
        admin_file = directory / ADMIN_PASSWORD_FILE
        admin_file.write_text(f"{admin_email}\n{password}\n")
        admin_file.chmod(0o600)
        return f"{LOCAL_USERS}: new password in {ADMIN_PASSWORD_FILE}; restart api"
    raise SystemExit(f"unknown secret {what!r}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--dir", default="secrets", type=Path)
    parser.add_argument("--admin-email", default="admin@agentflow.local")
    parser.add_argument("--db-user", default="agentflow")
    parser.add_argument("--db-name", default="agentflow")
    parser.add_argument(
        "--rotate",
        choices=["signing-key", "webhook-secret", "encryption-key", "admin-password"],
    )
    args = parser.parse_args(argv)
    directory: Path = args.dir
    if args.rotate:
        if not directory.is_dir():
            sys.stderr.write(f"{directory} does not exist; create secrets first\n")
            return 1
        print(rotate(directory, args.rotate, args.admin_email))
        return 0
    created = create_all(
        directory, db_user=args.db_user, db_name=args.db_name, admin_email=args.admin_email
    )
    print(f"created: {', '.join(created)}" if created else "all secret files already exist")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
