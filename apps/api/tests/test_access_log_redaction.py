"""uvicorn's access log records the full request line: secrets in the query must be redacted.

The OAuth callback is a GET carrying `code` and `state` in the URL (ADR-013). This test runs the
real app under a real uvicorn server and reads what the access logger actually emits.
"""

import logging
import socket
import threading
import time
from collections.abc import Iterator

import httpx
import pytest
import uvicorn

from app.main import create_app


class Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


@pytest.fixture
def served() -> Iterator[tuple[str, Capture]]:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="info", lifespan="off")
    )
    capture = Capture()
    access = logging.getLogger("uvicorn.access")
    access.addHandler(capture)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{port}", capture
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        access.removeHandler(capture)


def test_secrets_in_the_query_string_never_reach_the_access_log(
    served: tuple[str, Capture],
) -> None:
    base, capture = served

    httpx.get(
        f"{base}/integrations/gmail/callback",
        params={
            "code": "AUTH-CODE-SECRET",
            "state": "STATE-SECRET",
            "stream_token": "STREAM-SECRET",
            "access_token": "ACCESS-SECRET",
            "limit": "5",
        },
    )

    logged = "\n".join(capture.lines)
    assert "/integrations/gmail/callback" in logged  # the request is still logged
    for secret in ("AUTH-CODE-SECRET", "STATE-SECRET", "STREAM-SECRET", "ACCESS-SECRET"):
        assert secret not in logged
    assert "limit=5" in logged  # harmless parameters stay readable
