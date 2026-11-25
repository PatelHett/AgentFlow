"""Integration tests against the real dev stack (needs a running Docker daemon).

Uses a dedicated compose project and non-default host ports so it never touches a developer's
own `make up` stack or local services. Set AGENTFLOW_KEEP_STACK=1 to keep it running afterwards.
"""

import json
import os
import subprocess
import urllib.request
from collections.abc import Iterator
from typing import Any

import pytest
from helpers import BASE, DEV, compose

PROJECT = "agentflow-itest"
FILES = (BASE, DEV)
PORT_ENV = {
    "POSTGRES_HOST_PORT": "25433",
    "REDIS_HOST_PORT": "26380",
    "TEMPORAL_HOST_PORT": "27233",
    "TEMPORAL_UI_HOST_PORT": "28233",
    "API_HOST_PORT": "28000",
    "WEB_HOST_PORT": "23000",
}
LONG_RUNNING = ["postgres", "redis", "temporal", "temporal-ui", "api", "web", "worker"]


def dc(*args: str, check: bool = True, timeout: int = 900) -> subprocess.CompletedProcess[str]:
    return compose(*args, files=FILES, project=PROJECT, env=PORT_ENV, check=check, timeout=timeout)


def exec_in(service: str, *cmd: str) -> str:
    return str(dc("exec", "-T", service, *cmd).stdout.strip())


def http_get(port: str, path: str = "/") -> tuple[int, str]:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as resp:  # noqa: S310
        return resp.status, resp.read().decode()


@pytest.fixture(scope="module", autouse=True)
def stack() -> Iterator[None]:
    dc("up", "-d", "--build", "--wait", "--wait-timeout", "600")
    yield
    if os.environ.get("AGENTFLOW_KEEP_STACK") != "1":
        dc("down", "-v", "--remove-orphans", check=False)


def container_states() -> dict[str, dict[str, Any]]:
    out = dc("ps", "--all", "--format", "json").stdout.strip().splitlines()
    return {row["Service"]: row for row in map(json.loads, out)}


def wait_healthy(service: str) -> None:
    dc("up", "-d", "--wait", "--wait-timeout", "120", service)


# --- stack health -----------------------------------------------------------------------------


def test_long_running_containers_are_healthy() -> None:
    states = container_states()
    for name in LONG_RUNNING:
        assert states[name]["State"] == "running", name
        assert states[name]["Health"] == "healthy", name


def test_one_shot_setup_jobs_completed_successfully() -> None:
    states = container_states()
    for name in ["temporal-schema", "temporal-namespace"]:
        assert states[name]["State"] == "exited" and states[name]["ExitCode"] == 0, name


def test_postgres_accepts_connections_and_has_temporal_databases() -> None:
    user = "agentflow"
    assert exec_in("postgres", "psql", "-U", user, "-d", "agentflow", "-tAc", "select 1") == "1"
    dbs = exec_in(
        "postgres", "psql", "-U", user, "-d", "agentflow", "-tAc", "select datname from pg_database"
    ).split()
    assert {"agentflow", "temporal", "temporal_visibility"} <= set(dbs)


def test_redis_responds_to_ping() -> None:
    assert exec_in("redis", "redis-cli", "ping") == "PONG"


def test_temporal_server_is_serving_and_default_namespace_exists() -> None:
    base = ["run", "--rm", "--no-deps", "--entrypoint", "temporal", "temporal-namespace"]
    health = dc(*base, "operator", "cluster", "health", "--address", "temporal:7233")
    assert "SERVING" in health.stdout
    ns = dc(
        *base,
        "operator",
        "namespace",
        "describe",
        "--address",
        "temporal:7233",
        "--namespace",
        "default",
    )
    assert "default" in ns.stdout


def test_temporal_ui_is_accessible_from_the_host() -> None:
    status, body = http_get(PORT_ENV["TEMPORAL_UI_HOST_PORT"])
    assert status == 200
    assert "<!doctype html>" in body.lower()

    # The UI backend must also be able to talk to the Temporal server.
    status, body = http_get(PORT_ENV["TEMPORAL_UI_HOST_PORT"], "/api/v1/namespaces")
    assert status == 200
    names = [ns["namespaceInfo"]["name"] for ns in json.loads(body)["namespaces"]]
    assert "default" in names


# --- data persistence -------------------------------------------------------------------------


def test_postgres_data_survives_container_restart() -> None:
    psql = ["psql", "-U", "agentflow", "-d", "agentflow", "-tAc"]
    exec_in("postgres", *psql, "create table if not exists persist_check (v text)")
    exec_in("postgres", *psql, "insert into persist_check values ('survives')")

    dc("restart", "postgres")
    wait_healthy("postgres")

    assert exec_in("postgres", *psql, "select v from persist_check") == "survives"


def test_redis_data_survives_container_restart() -> None:
    exec_in("redis", "redis-cli", "set", "persist_check", "survives")
    exec_in("redis", "redis-cli", "bgrewriteaof")

    dc("restart", "redis")
    wait_healthy("redis")

    assert exec_in("redis", "redis-cli", "get", "persist_check") == "survives"


# --- app-to-infrastructure connectivity ---------------------------------------------------------

CONNECT = (
    "import socket,sys;"
    "pairs=(a.split(':') for a in sys.argv[1:]);"
    "[socket.create_connection((h,int(p)),timeout=5) for h,p in pairs]"
)


@pytest.mark.parametrize("service", ["api", "worker"])
def test_app_containers_reach_infrastructure_by_service_name(service: str) -> None:
    exec_in(service, "python", "-c", CONNECT, "postgres:5432", "redis:6379", "temporal:7233")


def test_api_health_is_served_on_the_host_port() -> None:
    status, body = http_get(PORT_ENV["API_HOST_PORT"], "/health")
    assert status == 200
    assert json.loads(body)["status"] == "ok"


def test_web_container_reaches_api_through_compose_network() -> None:
    status, body = http_get(PORT_ENV["WEB_HOST_PORT"])
    assert status == 200
    assert "API operational" in body
