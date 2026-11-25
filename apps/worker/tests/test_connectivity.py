import socket

import pytest

from worker.connectivity import wait_for_tcp


def test_returns_when_the_address_accepts_connections() -> None:
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]

        wait_for_tcp(f"127.0.0.1:{port}", timeout_seconds=2.0)


def test_raises_timeout_when_nothing_is_listening() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        free_port = probe.getsockname()[1]

    with pytest.raises(TimeoutError, match=str(free_port)):
        wait_for_tcp(f"127.0.0.1:{free_port}", timeout_seconds=0.5, interval_seconds=0.1)
