"""ADR-018 acceptance tests against the REAL production stack (needs a Docker daemon).

Everything is local: the production Compose stack under its own project name and host port, plus
the Moto S3 emulator under its own project and port. Nothing here touches the developer's `make
up` stack, a cloud, or real credentials. The stack is built and started from scratch, torn down
afterwards (AGENTFLOW_KEEP_STACK=1 keeps it for debugging).
"""

import json
import os
import re
import shutil
import ssl
import subprocess
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import boto3
import httpx
import pytest
from helpers import BASE, PROD, REPO_ROOT, compose

PROJECT = "agentflow-prod-test"
AWS_PROJECT = "agentflow-prod-test-aws"
HTTPS_PORT = "38443"
AWS_PORT = "34566"
STATE = REPO_ROOT / ".prod-test"
ENV_FILE = STATE / "prod.env"
SECRETS = STATE / "secrets"
AWS_FILE = REPO_ROOT / "docker-compose.aws.yml"
S3_ENDPOINT = f"http://127.0.0.1:{AWS_PORT}"
LONG_RUNNING = ["postgres", "redis", "temporal", "temporal-ui", "api", "web", "worker", "proxy"]
ONE_SHOT = ["migrate", "temporal-schema", "temporal-namespace"]
SECRET_FILES = [
    "postgres_password",
    "agentflow_database_url",
    "agentflow_auth_signing_key",
    "agentflow_local_users",
    "agentflow_billing_webhook_secret",
    "agentflow_encryption_keys",
]


def alembic_head() -> str:
    """The single Alembic head, derived from the migration scripts (never a hard-coded number)."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config(str(REPO_ROOT / "apps/api/alembic.ini"))
    config.set_main_option("script_location", str(REPO_ROOT / "apps/api/migrations"))
    heads = ScriptDirectory.from_config(config).get_heads()
    assert len(heads) == 1, heads
    return heads[0]


def dc(*args: str, check: bool = True, timeout: int = 900) -> subprocess.CompletedProcess[str]:
    return compose(
        *args,
        files=(BASE, PROD),
        project=PROJECT,
        env_file=ENV_FILE,
        check=check,
        timeout=timeout,
    )


def exec_in(service: str, *cmd: str) -> str:
    return dc("exec", "-T", service, *cmd).stdout.strip()


def secret(name: str) -> str:
    return (SECRETS / name).read_text().strip()


@dataclass
class Stack:
    admin_email: str
    admin_password: str
    ca: Path
    cookies: httpx.Cookies | None = None

    def client(self) -> httpx.Client:
        """A browser-like client: verifies the proxy's certificate against Caddy's local CA."""
        return httpx.Client(
            base_url=f"https://localhost:{HTTPS_PORT}",
            verify=ssl.create_default_context(cafile=str(self.ca)),
            timeout=60,
            # What a browser sends on a same-origin write; the BFF refuses writes without it.
            headers={
                "Origin": f"https://localhost:{HTTPS_PORT}",
                "Sec-Fetch-Site": "same-origin",
            },
        )

    @contextmanager
    def login(self) -> Iterator[httpx.Client]:
        """A signed-in browser. The login happens once per run and its cookies are reused, so the
        tests do not spend the (deliberately strict) login rate limit among themselves."""
        with self.client() as client:
            if self.cookies is None:
                response = client.post(
                    "/api/session",
                    json={"email": self.admin_email, "password": self.admin_password},
                )
                assert response.status_code == 200, response.text
                self.cookies = httpx.Cookies(client.cookies)
            else:
                client.cookies = httpx.Cookies(self.cookies)
            yield client


@pytest.fixture(scope="module")
def stack() -> Iterator[Stack]:
    STATE.mkdir(exist_ok=True)
    env = (REPO_ROOT / ".env.prod.example").read_text()
    env = re.sub(r"(?m)^PROXY_HTTPS_PORT=.*$", f"PROXY_HTTPS_PORT={HTTPS_PORT}", env)
    env = re.sub(r"(?m)^PUBLIC_ORIGIN=.*$", f"PUBLIC_ORIGIN=https://localhost:{HTTPS_PORT}", env)
    ENV_FILE.write_text(env + f"\nSECRETS_PATH={SECRETS}\n")
    if not (SECRETS / "postgres_password").exists():
        subprocess.run(  # noqa: S603
            [
                "uv",
                "run",
                "python",
                "infrastructure/ops/gen_secrets.py",
                "--dir",
                str(SECRETS),
                "--admin-email",
                "ops@example.org",
            ],
            cwd=REPO_ROOT,
            check=True,
            capture_output=True,
        )
    reuse = os.environ.get("AGENTFLOW_REUSE_STACK") == "1"
    if not reuse:
        dc("down", "-v", "--remove-orphans", check=False)
    dc("up", "-d", "--build", "--wait", "--wait-timeout", "600")
    compose(
        "up",
        "-d",
        "--wait",
        files=(AWS_FILE,),
        project=AWS_PROJECT,
        env={"AWS_HOST_PORT": AWS_PORT},
        env_file=None,
    )
    ca = STATE / "caddy-root.crt"
    ca.write_text(exec_in("proxy", "cat", "/data/caddy/pki/authorities/local/root.crt"))
    admin_email, admin_password = (SECRETS / "admin_password.txt").read_text().split()
    yield Stack(admin_email, admin_password, ca)
    if os.environ.get("AGENTFLOW_KEEP_STACK") != "1":
        dc("down", "-v", "--remove-orphans", check=False)
        compose(
            "down",
            "-v",
            "--remove-orphans",
            files=(AWS_FILE,),
            project=AWS_PROJECT,
            env={"AWS_HOST_PORT": AWS_PORT},
            env_file=None,
            check=False,
        )
        shutil.rmtree(STATE, ignore_errors=True)


def container_ids() -> dict[str, str]:
    rows = dc("ps", "--all", "--format", "json").stdout.strip().splitlines()
    return {row["Service"]: row["ID"] for row in map(json.loads, rows)}


def inspect(container: str) -> dict[str, Any]:
    out = subprocess.run(  # noqa: S603
        ["docker", "inspect", container], capture_output=True, text=True, check=True
    ).stdout
    data: dict[str, Any] = json.loads(out)[0]
    return data


# --- 1. the stack builds, starts from scratch with one command and is healthy ---------------------


def test_every_long_running_service_is_healthy_and_every_job_succeeded(stack: Stack) -> None:
    rows = {
        r["Service"]: r
        for r in map(json.loads, dc("ps", "--all", "--format", "json").stdout.splitlines())
    }
    for name in LONG_RUNNING:
        assert rows[name]["State"] == "running" and rows[name]["Health"] == "healthy", name
    for name in ONE_SHOT:
        assert rows[name]["State"] == "exited" and rows[name]["ExitCode"] == 0, name


@pytest.mark.skipif(
    os.environ.get("AGENTFLOW_REUSE_STACK") == "1", reason="needs a stack started from scratch"
)
def test_the_migration_job_ran_before_the_application_started(stack: Stack) -> None:
    ids = container_ids()
    migrated = inspect(ids["migrate"])["State"]["FinishedAt"]
    for service in ("api", "worker"):
        assert inspect(ids[service])["State"]["StartedAt"] >= migrated, service
    tables = exec_in(
        "postgres",
        "sh",
        "-c",
        'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "select version_num from alembic_version"',
    )
    assert tables == alembic_head()


# --- 2. hardening is real at runtime ---------------------------------------------------------------


@pytest.mark.parametrize("service", [*LONG_RUNNING, "migrate"])
def test_running_containers_carry_the_hardening(service: str, stack: Stack) -> None:
    info = inspect(container_ids()[service])
    host = info["HostConfig"]

    assert host["ReadonlyRootfs"] is True
    assert host["CapDrop"] == ["ALL"] and not host["CapAdd"]
    assert any("no-new-privileges" in o for o in host["SecurityOpt"])
    assert host["Privileged"] is False
    assert host["Memory"] > 0 and host["NanoCpus"] > 0 and host["PidsLimit"] > 0


@pytest.mark.parametrize(
    "service", ["api", "web", "worker", "proxy", "postgres", "redis", "temporal"]
)
def test_processes_do_not_run_as_root(service: str, stack: Stack) -> None:
    assert exec_in(service, "id", "-u") != "0"


@pytest.mark.parametrize("service", ["api", "web", "worker"])
def test_the_root_filesystem_is_not_writable(service: str, stack: Stack) -> None:
    result = dc("exec", "-T", service, "sh", "-c", "touch /app/should-not-exist", check=False)
    assert result.returncode != 0
    assert "Read-only file system" in result.stderr or "Permission denied" in result.stderr
    # scratch space (tmpfs) still works
    assert dc("exec", "-T", service, "sh", "-c", "touch /tmp/ok", check=False).returncode == 0


@pytest.mark.parametrize("service", ["api", "worker", "web"])
def test_application_images_contain_no_dev_or_package_tooling(service: str, stack: Stack) -> None:
    for tool in ("uv", "pip", "npm", "pnpm", "npx", "gcc"):
        result = dc("exec", "-T", service, "sh", "-c", f"command -v {tool}", check=False)
        assert result.returncode != 0, f"{tool} present in {service}"


def test_only_the_proxy_publishes_a_port(stack: Stack) -> None:
    for name, container in container_ids().items():
        ports = inspect(container)["NetworkSettings"]["Ports"] or {}
        published = {p: b for p, b in ports.items() if b}
        if name == "proxy":
            assert list(published) == ["8443/tcp"]
            assert published["8443/tcp"][0]["HostIp"] == "127.0.0.1"
            assert published["8443/tcp"][0]["HostPort"] == HTTPS_PORT
        else:
            assert not published, f"{name} publishes {published}"


def test_the_data_network_has_no_route_to_the_internet(stack: Stack) -> None:
    control = dc("exec", "-T", "postgres", "sh", "-c", "nc -z -w 3 redis 6379", check=False)
    outside = dc("exec", "-T", "postgres", "sh", "-c", "nc -z -w 3 1.1.1.1 53", check=False)

    assert control.returncode == 0, "the tool works and the internal network is reachable"
    assert outside.returncode != 0


def test_no_secret_value_is_visible_in_container_configuration(stack: Stack) -> None:
    configs = json.dumps([inspect(c) for c in container_ids().values()])
    for name in SECRET_FILES:
        for value in secret(name).replace(",", "\n").split("\n"):
            value = value.split(":", 1)[-1] if name == "agentflow_encryption_keys" else value
            if len(value) >= 16:
                assert value not in configs, f"{name} is visible in docker inspect"


def test_secrets_are_mounted_as_files_only_where_needed(stack: Stack) -> None:
    api = exec_in("api", "ls", "/run/secrets")
    worker = exec_in("worker", "ls", "/run/secrets")
    web = dc("exec", "-T", "web", "sh", "-c", "ls /run/secrets", check=False)

    assert "agentflow_auth_signing_key" in api and "agentflow_auth_signing_key" not in worker
    assert "agentflow_database_url" in worker
    assert web.returncode != 0, "the web tier gets no secrets"


# --- 3. startup refuses dev defaults and weak secrets ---------------------------------------------


def run_api(*env: str) -> subprocess.CompletedProcess[str]:
    args = ["run", "--rm", "--no-deps"]
    for item in env:
        args += ["-e", item]
    return dc(*args, "api", "python", "-c", "import app.main", check=False)


def test_the_api_starts_with_the_generated_secrets(stack: Stack) -> None:
    assert run_api().returncode == 0


@pytest.mark.parametrize(
    "override",
    [
        "AGENTFLOW_AUTH_PROVIDER=dev",
        "AGENTFLOW_AUTH_SIGNING_KEY=",
        "AGENTFLOW_AUTH_SIGNING_KEY=dev-signing-key-dev-signing-key-dev-signing-key",
        "AGENTFLOW_AUTH_SIGNING_KEY=short",
        "AGENTFLOW_DATABASE_URL=postgresql+psycopg://agentflow:agentflow_dev_only@postgres:5432/agentflow",
        "AGENTFLOW_BILLING_WEBHOOK_SECRET=weak",
        "AGENTFLOW_CORS_ALLOWED_ORIGINS=*",
    ],
)
def test_the_api_refuses_to_start_with_dev_defaults_or_weak_secrets(
    override: str, stack: Stack
) -> None:
    result = run_api(override)

    assert result.returncode != 0
    assert "unsafe production configuration" in result.stderr
    assert "agentflow_dev_only" not in result.stderr  # the refusal never echoes the value
    assert "dev-signing-key" not in result.stderr


def test_the_worker_refuses_a_dev_database_password(stack: Stack) -> None:
    result = dc(
        "run",
        "--rm",
        "--no-deps",
        "-e",
        "AGENTFLOW_DATABASE_URL=postgresql+psycopg://agentflow:agentflow_dev_only@postgres:5432/x",
        "worker",
        "python",
        "-m",
        "worker",
        check=False,
    )

    assert result.returncode != 0
    assert "unsafe production configuration" in result.stderr
    assert "agentflow_dev_only" not in result.stderr


# --- 4. HTTP hardening with real requests through the TLS proxy ----------------------------------


def test_the_proxy_serves_a_certificate_from_its_internal_ca_and_no_plain_http(
    stack: Stack,
) -> None:
    with stack.client() as client:  # verification against the exported CA: raises if untrusted
        # "/" redirects to /workflows; /status is a plain page that answers 200
        assert client.get("/status").status_code == 200
    with pytest.raises(httpx.HTTPError):  # an unknown CA is not trusted by default
        httpx.get(f"https://localhost:{HTTPS_PORT}/", timeout=10)
    with pytest.raises(httpx.HTTPError):  # plain HTTP to the TLS port is not served
        httpx.get(f"http://localhost:{HTTPS_PORT}/", timeout=10).raise_for_status()


def test_web_responses_carry_the_security_headers_and_hsts(stack: Stack) -> None:
    with stack.client() as client:
        headers = client.get("/").headers

    csp = headers["content-security-policy"]
    assert "frame-ancestors 'none'" in csp and "object-src 'none'" in csp
    assert "unsafe-eval" not in csp
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "DENY"
    assert headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert headers["strict-transport-security"].startswith("max-age=")
    assert "x-powered-by" not in headers and "server" not in headers


def test_api_responses_carry_the_security_headers_and_a_trace_id(stack: Stack) -> None:
    with stack.client() as client:
        response = client.post("/billing/webhooks/mock", content=b"{}")

    assert response.status_code == 400  # unsigned: rejected, but served by the API
    assert response.headers["content-security-policy"].startswith("default-src 'none'")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["strict-transport-security"]
    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["x-trace-id"])


def test_the_api_has_no_cors_headers_for_a_foreign_origin(stack: Stack) -> None:
    with stack.client() as client:
        response = client.post(
            "/billing/webhooks/mock", content=b"{}", headers={"Origin": "https://evil.example"}
        )
        preflight = client.options(
            "/billing/webhooks/mock",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "POST",
            },
        )

    assert "access-control-allow-origin" not in response.headers
    assert "access-control-allow-origin" not in preflight.headers


def test_oversized_request_bodies_are_rejected_at_the_proxy(stack: Stack) -> None:
    with stack.client() as client:
        huge = client.post("/billing/webhooks/mock", content=b"x" * (3 * 1024 * 1024))
        large = client.post("/billing/webhooks/mock", content=b"x" * (1536 * 1024))
        bff = client.post("/api/session", content=b"x" * (3 * 1024 * 1024))

    assert huge.status_code == 413  # Caddy (1 MB), before the application sees a byte
    assert large.status_code == 413
    assert bff.status_code == 413


def test_the_bff_refuses_cross_site_writes_and_internal_paths(stack: Stack) -> None:
    with stack.client() as client:
        csrf = client.post(
            "/api/session",
            json={"email": "a@example.org"},
            headers={"Origin": "https://evil.example"},
        )
        fetch_metadata = client.post(
            "/api/session",
            json={"email": "a@example.org"},
            headers={"Sec-Fetch-Site": "cross-site"},
        )
        internal = client.get("/api/backend/billing/webhooks/mock")

    assert csrf.status_code == 403 and fetch_metadata.status_code == 403
    assert internal.status_code == 404


# --- 5. authentication in production ----------------------------------------------------------------


def test_the_dev_login_is_disabled_and_a_wrong_password_is_refused(stack: Stack) -> None:
    with stack.client() as client:
        dev = client.post("/api/session", json={"email": "someone@example.org"})
        wrong = client.post(
            "/api/session", json={"email": stack.admin_email, "password": "not the password"}
        )
        unknown = client.post(
            "/api/session", json={"email": "nobody@example.org", "password": "whatever-12345"}
        )

    assert dev.status_code == wrong.status_code == unknown.status_code == 401
    assert dev.json() == wrong.json() == unknown.json()  # no user enumeration


def test_session_cookies_are_httponly_strict_secure_and_not_in_the_body(stack: Stack) -> None:
    with stack.client() as client:
        response = client.post(
            "/api/session", json={"email": stack.admin_email, "password": stack.admin_password}
        )
        cookies = response.headers.get_list("set-cookie")

    assert len(cookies) == 2
    for cookie in cookies:
        lowered = cookie.lower()
        assert "httponly" in lowered and "samesite=strict" in lowered and "secure" in lowered
        assert "path=/api" in lowered
    assert "access_token" not in response.text and "refresh_token" not in response.text


# --- 6. an end-to-end workflow execution in the production stack ------------------------------------


def node(node_id: str, node_type: str, config: dict[str, Any] | None = None) -> dict[str, Any]:
    category = node_type.split(".")[0]
    return {
        "id": node_id,
        "type": node_type,
        "category": category,
        "config": config or {},
        "inputs": [],
        "outputs": [],
        "metadata": {"label": node_id, "description": None, "position": {"x": 0, "y": 0}},
        "execution": {"timeout_seconds": None, "max_attempts": 1, "retry_backoff_seconds": 0},
    }


def chain(length: int) -> dict[str, Any]:
    """trigger -> double -> ... : deterministic built-in nodes, no LLM and no network."""
    nodes = [node("start", "trigger.manual")]
    nodes += [
        node(f"n{i}", "action.transform", {"expression": "input.n * 2"}) for i in range(length)
    ]
    edges = [
        {"id": f"{a['id']}-{b['id']}", "source": a["id"], "target": b["id"], "source_handle": None}
        for a, b in zip(nodes, nodes[1:], strict=False)
    ]
    return {"schema_version": "1.0", "nodes": nodes, "edges": edges}


def create_workflow(client: httpx.Client, definition: dict[str, Any]) -> tuple[str, str]:
    suffix = uuid.uuid4().hex[:8]
    org = client.post(
        "/api/backend/organizations", json={"name": f"Org {suffix}", "slug": f"org-{suffix}"}
    )
    assert org.status_code == 201, org.text
    org_id = org.json()["id"]
    base = f"/api/backend/organizations/{org_id}"
    project = client.post(f"{base}/projects", json={"name": "p"})
    assert project.status_code == 201, project.text
    workflow = client.post(
        f"{base}/workflows", json={"project_id": project.json()["id"], "name": "chain"}
    )
    assert workflow.status_code == 201, workflow.text
    workflow_id = workflow.json()["id"]
    version = client.post(
        f"{base}/workflows/{workflow_id}/versions", json={"definition": definition}
    )
    assert version.status_code == 201, version.text
    return org_id, workflow_id


def start_execution(client: httpx.Client, org: str, workflow: str) -> httpx.Response:
    return client.post(
        f"/api/backend/organizations/{org}/executions",
        json={"workflow_id": workflow, "input": {"n": 3}},
    )


def wait_for(
    client: httpx.Client, org: str, execution: str, status: str, timeout: float = 120
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    body: dict[str, Any] = {}
    while time.monotonic() < deadline:
        body = client.get(f"/api/backend/organizations/{org}/executions/{execution}").json()
        if body["status"] == status:
            return body
        if body["status"] in {"FAILED", "CANCELLED", "TIMED_OUT"} and status not in {
            body["status"]
        }:
            pytest.fail(f"execution ended as {body['status']}: {body}")
        time.sleep(0.5)
    pytest.fail(f"execution did not reach {status}: {body}")


def test_a_workflow_runs_end_to_end_through_the_proxy_the_bff_the_api_and_the_worker(
    stack: Stack,
) -> None:
    with stack.login() as client:
        me = client.get("/api/backend/auth/me")
        assert me.status_code == 200 and me.json()["email"] == stack.admin_email
        org, workflow = create_workflow(client, chain(3))

        started = start_execution(client, org, workflow)
        assert started.status_code == 201, started.text
        execution = started.json()["id"]
        trace_id = started.headers["x-trace-id"]
        done = wait_for(client, org, execution, "COMPLETED")
        steps = client.get(f"/api/backend/organizations/{org}/executions/{execution}/steps").json()[
            "items"
        ]

    assert done["trace_id"] == trace_id
    assert sorted(s["node_id"] for s in steps) == ["n0", "n1", "n2", "start"]
    assert {s["status"] for s in steps} == {"COMPLETED"}
    # the same trace id joins the API request log and the worker's node logs
    api_lines = json_lines(dc("logs", "--no-log-prefix", "api").stdout)
    worker_lines = json_lines(dc("logs", "--no-log-prefix", "worker").stdout)
    assert any(
        line.get("trace_id") == trace_id and line.get("path", "").endswith("/executions")
        for line in api_lines
    )
    assert {line["node_id"] for line in worker_lines if line.get("trace_id") == trace_id} >= {
        "start",
        "n0",
        "n2",
    }


def json_lines(text: str) -> list[dict[str, Any]]:
    parsed = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("{"):
            parsed.append(json.loads(line))
    return parsed


def test_application_logs_are_json_with_trace_ids_and_never_contain_secrets(stack: Stack) -> None:
    with stack.login() as client:  # generate some traffic, including an auth failure
        client.get("/api/backend/auth/me")
        client.post(
            "/api/session", json={"email": stack.admin_email, "password": "wrong password!"}
        )
    secrets = [secret(n) for n in SECRET_FILES]
    secrets += [stack.admin_password, secret("postgres_password")]
    secrets += [part.split(":", 1)[-1] for part in secret("agentflow_encryption_keys").split(",")]
    for service in ("api", "worker", "web", "proxy", "migrate", "postgres"):
        logs = (
            dc("logs", "--no-log-prefix", service).stdout
            + dc("logs", "--no-log-prefix", service).stderr
        )
        for value in secrets:
            assert value not in logs, f"a secret appears in the {service} logs"
    api_lines = [
        ln for ln in dc("logs", "--no-log-prefix", "api").stdout.splitlines() if ln.strip()
    ]
    assert api_lines
    for line in api_lines:
        entry = json.loads(line)  # every line is JSON
        assert {"ts", "level", "logger", "service", "message"} <= set(entry)
        if entry["logger"] == "agentflow.api.access":
            assert re.fullmatch(r"[0-9a-f]{32}", entry["trace_id"])
            assert "?" not in entry["path"]


# --- 7. worker recovery in the production stack ---------------------------------------------------------


def step_count(org: str, execution: str) -> int:
    out = exec_in(
        "postgres",
        "sh",
        "-c",
        f'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "select count(*) from execution_steps where execution_id = \'{execution}\' and status = \'COMPLETED\'"',
    )
    return int(out)


def test_killing_the_worker_mid_run_is_recovered_and_the_execution_completes(stack: Stack) -> None:
    length = 150
    with stack.login() as client:
        org, workflow = create_workflow(client, chain(length))
        execution = start_execution(client, org, workflow).json()["id"]
        deadline = time.monotonic() + 60
        while step_count(org, execution) < 8:  # genuinely mid-run
            assert time.monotonic() < deadline, "execution never started"
            time.sleep(0.05)
        before_kill = step_count(org, execution)
        assert before_kill < length + 1, "the run already finished: the kill would prove nothing"
        subprocess.run(  # noqa: S603
            ["docker", "kill", "--signal", "SIGKILL", container_ids()["worker"]],
            check=True,
            capture_output=True,
        )
        # restart policy brings it back; if the daemon is slow, make sure it is started
        dc("up", "-d", "--no-deps", "--wait", "--wait-timeout", "120", "worker")
        done = wait_for(client, org, execution, "COMPLETED", timeout=180)
        steps = client.get(
            f"/api/backend/organizations/{org}/executions/{execution}/steps?limit=200"
        ).json()["items"]

    assert done["status"] == "COMPLETED"
    completed = [s["node_id"] for s in steps if s["status"] == "COMPLETED"]
    assert len(completed) == len(set(completed)) == length + 1  # no node completed twice


def test_the_worker_container_reports_healthy_again_after_the_kill(stack: Stack) -> None:
    rows = {
        r["Service"]: r
        for r in map(json.loads, dc("ps", "--all", "--format", "json").stdout.splitlines())
    }
    assert rows["worker"]["Health"] == "healthy"


# --- 8. backup, restore, verification and migrations on a copy ---------------------------------------------


def ops_env() -> dict[str, str]:
    return {
        **os.environ,
        "AWS_ENDPOINT_URL": S3_ENDPOINT,
        "AWS_ACCESS_KEY_ID": "test",  # dummy: the local emulator ignores credentials
        "AWS_SECRET_ACCESS_KEY": "test",
        "AWS_DEFAULT_REGION": "us-east-1",
        "AGENTFLOW_COMPOSE_FILES": f"{BASE}:{PROD}",
        "AGENTFLOW_COMPOSE_PROJECT": PROJECT,
        "AGENTFLOW_COMPOSE_ENV_FILE": str(ENV_FILE),
    }


def ops(script: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        ["uv", "run", "python", f"infrastructure/aws/{script}", *args],
        cwd=REPO_ROOT,
        env=ops_env(),
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )


def s3() -> Any:  # noqa: ANN401
    return boto3.client(
        "s3",
        endpoint_url=S3_ENDPOINT,
        region_name="us-east-1",
        aws_access_key_id="test",
        aws_secret_access_key="test",  # noqa: S106
    )


def backup_keys() -> list[str]:
    listing = s3().list_objects_v2(Bucket="agentflow-backups", Prefix="postgres/")
    return sorted(o["Key"] for o in listing.get("Contents", []))


def test_backup_restores_into_a_fresh_database_and_the_data_verifies(stack: Stack) -> None:
    with stack.login() as client:  # make sure there is real application data to protect
        create_workflow(client, chain(2))
    live_before = exec_in(
        "postgres",
        "sh",
        "-c",
        'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "select count(*) from workflow_executions"',
    )

    backup = ops("backup_db.py", "--keep", "5")
    assert backup.returncode == 0, backup.stderr
    restore = ops("restore_db.py", "--migrate-check")

    assert restore.returncode == 0, restore.stderr
    assert "all checksums match" in restore.stdout
    assert "Migration round trip on the copy ok" in restore.stdout
    manifest_key = [k for k in backup_keys() if k.endswith(".manifest.json")][-1]
    manifest = json.loads(
        s3().get_object(Bucket="agentflow-backups", Key=manifest_key)["Body"].read()
    )
    assert manifest["tables"]["users"]["rows"] >= 1
    assert manifest["tables"]["workflow_executions"]["rows"] == int(live_before)
    assert "agentflow_restore_" not in exec_in(  # the temporary copy was dropped
        "postgres",
        "sh",
        "-c",
        'psql -U "$POSTGRES_USER" -d postgres -tAc "select datname from pg_database"',
    )


def test_a_corrupted_backup_or_manifest_fails_verification(stack: Stack) -> None:
    assert ops("backup_db.py").returncode == 0
    manifest_key = [k for k in backup_keys() if k.endswith(".manifest.json")][-1]
    body = json.loads(s3().get_object(Bucket="agentflow-backups", Key=manifest_key)["Body"].read())
    body["tables"]["users"]["rows"] += 1
    s3().put_object(Bucket="agentflow-backups", Key=manifest_key, Body=json.dumps(body).encode())

    restore = ops("restore_db.py", "--key", manifest_key.removesuffix(".manifest.json"))

    assert restore.returncode == 3
    assert "users: rows" in restore.stderr


def test_restore_never_touches_the_live_database(stack: Stack) -> None:
    live = exec_in("postgres", "sh", "-c", 'printf %s "$POSTGRES_DB"')

    refused = ops("restore_db.py", "--target", live)

    assert refused.returncode == 1
    assert "refusing to restore over the live database" in refused.stderr


def test_backup_retention_keeps_only_the_newest_backups(stack: Stack) -> None:
    for _ in range(3):
        assert ops("backup_db.py", "--keep", "2").returncode == 0

    dumps = [k for k in backup_keys() if k.endswith(".dump")]
    manifests = [k for k in backup_keys() if k.endswith(".manifest.json")]

    assert len(dumps) == 2 and len(manifests) == 2


def test_the_backup_scripts_refuse_to_run_without_an_explicit_target(stack: Stack) -> None:
    env = {k: v for k, v in ops_env().items() if k != "AWS_ENDPOINT_URL"}
    env["HOME"] = str(STATE)  # no ~/.aws credentials in reach
    result = subprocess.run(  # noqa: S603
        ["uv", "run", "python", "infrastructure/aws/backup_db.py"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0 and "AGENTFLOW_ALLOW_REAL_AWS" in result.stderr


# --- 9. rate limiting with real requests (last: it consumes the login budget) -------------------


def test_rate_limits_answer_429_with_retry_after_and_do_not_say_which_limiter_fired(
    stack: Stack,
) -> None:
    with stack.client() as client:
        webhook = [client.post("/billing/webhooks/mock", content=b"{}") for _ in range(130)]
        login = [
            client.post(
                "/api/session",
                json={"email": "victim@example.org", "password": f"guess-{i}-xxxxxx"},
            )
            for i in range(14)
        ]

    blocked_webhook = [r for r in webhook if r.status_code == 429]
    blocked_login = [r for r in login if r.status_code == 429]
    assert blocked_webhook and blocked_login
    for response in (*blocked_webhook, *blocked_login):
        assert int(response.headers["retry-after"]) >= 1
    assert blocked_webhook[0].json() == {"detail": "rate limit exceeded"}
    assert blocked_login[0].json() == {"detail": "rate limit exceeded"}
