"""Throwaway API for the Playwright suite (ADR-006).

Creates a uniquely named database next to the one in AGENTFLOW_DATABASE_URL, migrates and seeds it,
serves the API from this checkout on the given port, and drops the database on shutdown (Playwright
stops web servers with SIGTERM). It never touches the base database or any Docker container.

Usage: uv run python apps/web/e2e/support/api_server.py [port]
"""

import os
import secrets
import signal
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from types import FrameType

from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

API_ROOT = Path(__file__).resolve().parents[4] / "apps" / "api"


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8100
    base = make_url(os.environ["AGENTFLOW_DATABASE_URL"])
    name = f"agentflow_e2e_{uuid.uuid4().hex[:12]}"
    throwaway = base.set(database=name)
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT")
    url_file = Path(tempfile.gettempdir()) / f"agentflow_e2e_db_url_{port}"
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        os.environ["AGENTFLOW_DATABASE_URL"] = throwaway.render_as_string(hide_password=False)
        os.environ["AGENTFLOW_ENVIRONMENT"] = "development"
        os.environ.setdefault("AGENTFLOW_AUTH_SIGNING_KEY", secrets.token_urlsafe(48))
        # Storing provider API keys (ADR-023) needs an encryption key; a throwaway one for e2e.
        os.environ["AGENTFLOW_ENCRYPTION_KEYS"] = "e2e:" + Fernet.generate_key().decode()

        cfg = Config(str(API_ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(API_ROOT / "migrations"))
        cfg.set_main_option(
            "sqlalchemy.url", throwaway.render_as_string(hide_password=False).replace("%", "%%")
        )
        command.upgrade(cfg, "head")

        # Imported after the environment is set: settings are read when the app starts.
        from app.core.database import make_engine, make_session_factory
        from app.seed import seed_development_data

        engine = make_engine(throwaway.render_as_string(hide_password=False))
        with make_session_factory(engine)() as session, session.begin():
            seed_development_data(session)
        engine.dispose()

        # ADR-032: Execution fixtures for the timeline e2e, and the database address for the
        # helper that appends events to the live one (a file next to nothing sensitive: the
        # database is throwaway and dropped below).
        from timeline_fixtures import seed_timeline_fixtures

        seed_timeline_fixtures(throwaway.render_as_string(hide_password=False))
        url_file.write_text(throwaway.render_as_string(hide_password=False))

        # uvicorn re-raises SIGTERM after shutting down, which would skip the cleanup below; so it
        # runs as a child process and this parent owns the signals and the database.
        server = subprocess.Popen(  # noqa: S603
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--app-dir",
                str(API_ROOT),
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--log-level",
                "warning",
            ]
        )

        def stop(signum: int, frame: FrameType | None) -> None:
            server.terminate()

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        server.wait()
    finally:
        url_file.unlink(missing_ok=True)
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


if __name__ == "__main__":
    main()
