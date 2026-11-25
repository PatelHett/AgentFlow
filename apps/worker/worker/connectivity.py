import socket
import time


def wait_for_tcp(address: str, timeout_seconds: float, interval_seconds: float = 1.0) -> None:
    """Block until `host:port` accepts a TCP connection, or raise TimeoutError."""
    host, _, port = address.rpartition(":")
    deadline = time.monotonic() + timeout_seconds
    while True:
        try:
            with socket.create_connection((host, int(port)), timeout=1.0):
                return
        except OSError:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"{address} not reachable after {timeout_seconds}s") from None
            time.sleep(interval_seconds)
