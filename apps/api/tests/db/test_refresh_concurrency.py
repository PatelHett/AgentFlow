"""Two concurrent refreshes with the same token: the row lock lets exactly one win (ADR-004).

Real, separate database connections on a throwaway database with committed data.
"""

import threading
from collections.abc import Iterator

import pytest
from alembic import command
from db_support import TEST_SIGNING_KEY, FakeClock, alembic_config
from pydantic import SecretStr
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.schemas.auth import TokenResponse
from app.services.auth import AuthService
from app.services.errors import AuthenticationError
from app.services.oidc import DevOidcProvider

SETTINGS = Settings(
    _env_file=None, environment="test", auth_signing_key=SecretStr(TEST_SIGNING_KEY)
)
CLOCK = FakeClock()


@pytest.fixture
def engine(fresh_database: URL) -> Iterator[Engine]:
    command.upgrade(alembic_config(fresh_database), "head")
    engine = create_engine(fresh_database, pool_size=6)
    yield engine
    engine.dispose()


def service(engine: Engine) -> tuple[AuthService, Session]:
    session = Session(engine)
    return AuthService(session, SETTINGS, DevOidcProvider, CLOCK), session


def test_only_one_of_two_concurrent_refreshes_succeeds_and_the_reuse_kills_the_session(
    engine: Engine,
) -> None:
    auth, session = service(engine)
    tokens = auth.login("dev:racer@example.com")
    session.close()
    barrier = threading.Barrier(2)
    results: list[TokenResponse | AuthenticationError] = []

    def attempt() -> None:
        worker, worker_session = service(engine)
        try:
            barrier.wait()
            results.append(worker.refresh(tokens.refresh_token))
        except AuthenticationError as exc:
            results.append(exc)
        finally:
            worker_session.close()

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    winners = [r for r in results if isinstance(r, TokenResponse)]
    losers = [r for r in results if isinstance(r, AuthenticationError)]
    assert (len(winners), len(losers)) == (1, 1)
    # The loser looked exactly like a replay of a rotated token, so the family is revoked.
    with engine.connect() as conn:
        revoked = conn.execute(
            text("select count(*) from auth_sessions where revoked_at is not null")
        ).scalar_one()
    assert revoked == 1
    survivor, survivor_session = service(engine)
    with pytest.raises(AuthenticationError):
        survivor.refresh(winners[0].refresh_token)
    survivor_session.close()
