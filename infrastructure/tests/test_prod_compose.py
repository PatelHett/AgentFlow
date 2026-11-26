"""ADR-018 contract tests over the RENDERED production configuration and the build files.

No daemon needed: these catch a regression in the hardening before anything is started.
"""

import datetime as dt
import re
from pathlib import Path
from typing import Any

import pytest
from helpers import BASE, PROD, REPO_ROOT, rendered_config

ALL_SERVICES = [
    "postgres",
    "redis",
    "temporal-schema",
    "temporal",
    "temporal-namespace",
    "temporal-ui",
    "migrate",
    "api",
    "web",
    "worker",
    "proxy",
]
LONG_RUNNING = ["postgres", "redis", "temporal", "temporal-ui", "api", "web", "worker", "proxy"]
APP = ["api", "web", "worker", "migrate"]
IMAGE_PIN = re.compile(r"^[\w./-]+:[\w.-]+@sha256:[0-9a-f]{64}$")
STRONG_ENV = {"SECRETS_PATH": "./secrets"}


@pytest.fixture(scope="module")
def services() -> dict[str, Any]:
    config = rendered_config((BASE, PROD), env_file=REPO_ROOT / ".env.prod.example")
    return dict(config["services"])


@pytest.mark.parametrize("name", ALL_SERVICES)
def test_every_container_is_hardened(name: str, services: dict[str, Any]) -> None:
    svc = services[name]

    assert svc["read_only"] is True, "read-only root filesystem"
    assert svc["cap_drop"] == ["ALL"], "all Linux capabilities dropped"
    assert "no-new-privileges:true" in svc["security_opt"]
    assert not svc.get("privileged")
    assert not svc.get("cap_add"), "no capability is added back"
    assert svc["deploy"]["resources"]["limits"]["memory"], "memory limit"
    assert svc["deploy"]["resources"]["limits"]["cpus"], "cpu limit"
    assert svc["deploy"]["resources"]["limits"]["pids"], "process limit"
    assert svc["logging"]["options"]["max-size"], "log rotation"


@pytest.mark.parametrize("name", ALL_SERVICES)
def test_no_privileged_host_access(name: str, services: dict[str, Any]) -> None:
    svc = services[name]

    assert svc.get("network_mode") != "host"
    assert svc.get("pid") != "host"
    for mount in svc.get("volumes", []):
        assert "docker.sock" not in str(mount.get("source", "")), "no Docker socket"
        if mount["type"] == "bind":
            assert mount.get("read_only") is True, f"{name}: writable bind mount {mount}"


@pytest.mark.parametrize("name", LONG_RUNNING)
def test_long_running_containers_restart_and_have_health_checks(
    name: str, services: dict[str, Any]
) -> None:
    assert services[name]["restart"] == "unless-stopped"
    assert services[name]["healthcheck"]["test"]


@pytest.mark.parametrize("name", ["migrate", "temporal-schema", "temporal-namespace"])
def test_one_shot_jobs_do_not_restart(name: str, services: dict[str, Any]) -> None:
    assert services[name]["restart"] == "no"


def test_only_the_reverse_proxy_publishes_a_port_and_only_on_loopback(
    services: dict[str, Any],
) -> None:
    published = {n: s["ports"] for n, s in services.items() if s.get("ports")}

    assert set(published) == {"proxy"}
    (port,) = published["proxy"]
    assert port["host_ip"] == "127.0.0.1"
    assert port["target"] == 8443


def test_databases_and_temporal_are_on_an_internal_network_only(services: dict[str, Any]) -> None:
    config = rendered_config((BASE, PROD), env_file=REPO_ROOT / ".env.prod.example")
    assert config["networks"]["data"]["internal"] is True
    for name in ["postgres", "redis", "temporal", "temporal-ui", "migrate"]:
        assert set(services[name]["networks"]) == {"data"}, name
    assert "data" in services["api"]["networks"] and "data" in services["worker"]["networks"]
    assert set(services["proxy"]["networks"]) == {"default"}
    assert set(services["web"]["networks"]) == {"default"}  # the web tier never sees the databases


def test_third_party_images_are_pinned_by_tag_and_digest(services: dict[str, Any]) -> None:
    third_party = [
        "postgres",
        "redis",
        "temporal-schema",
        "temporal",
        "temporal-namespace",
        "temporal-ui",
        "proxy",
    ]
    for name in third_party:
        assert IMAGE_PIN.match(services[name]["image"]), (name, services[name]["image"])


@pytest.mark.parametrize("dockerfile", ["api", "worker", "web"])
def test_dockerfile_base_images_are_pinned_by_tag_and_digest(dockerfile: str) -> None:
    text = (REPO_ROOT / "infrastructure" / "docker" / f"{dockerfile}.Dockerfile").read_text()
    references = re.findall(r"^(?:FROM|COPY --from=)\s*(?:--from=)?(\S+)", text, re.MULTILINE)
    external = [r for r in references if r not in {"base", "builder", "dev", "prod"}]
    assert external, dockerfile
    for ref in external:
        assert IMAGE_PIN.match(ref), f"{dockerfile}.Dockerfile: {ref} is not pinned by digest"


@pytest.mark.parametrize("dockerfile", ["api", "worker", "web"])
def test_the_production_stage_is_non_root_and_free_of_dev_tooling(dockerfile: str) -> None:
    text = (REPO_ROOT / "infrastructure" / "docker" / f"{dockerfile}.Dockerfile").read_text()
    prod = text[text.index("AS prod") :]

    assert re.search(r"^USER agentflow$", prod, re.MULTILINE), "runs as an unprivileged user"
    assert "uid 10001" in prod or "--uid 10001" in prod
    assert "COPY --from=ghcr.io/astral-sh/uv" not in prod, "no package manager in the runtime image"
    assert "pnpm" not in prod.replace("pnpm-lock", "")
    assert "--reload" not in prod
    assert "pytest" not in prod and "ruff" not in prod and "mypy" not in prod


@pytest.mark.parametrize("dockerfile", ["api", "worker", "web"])
def test_no_secret_is_baked_into_an_image(dockerfile: str) -> None:
    text = (REPO_ROOT / "infrastructure" / "docker" / f"{dockerfile}.Dockerfile").read_text()
    assert not re.search(
        r"(?i)\b(ENV|ARG)\s+\w*(PASSWORD|SECRET|TOKEN|API_KEY|SIGNING_KEY)\w*", text
    )
    assert "COPY .env" not in text and "COPY secrets" not in text
    ignored = (REPO_ROOT / ".dockerignore").read_text().splitlines()
    assert {".env", "secrets"} <= set(ignored) or ".env.*" in ignored


def test_api_runs_without_an_access_log_and_server_header() -> None:
    text = (REPO_ROOT / "infrastructure" / "docker" / "api.Dockerfile").read_text()
    cmd = text[text.rindex("CMD") :]

    assert "--no-access-log" in cmd and "--no-server-header" in cmd


def test_secrets_are_docker_secrets_and_never_environment_values(services: dict[str, Any]) -> None:
    config = rendered_config((BASE, PROD), env_file=REPO_ROOT / ".env.prod.example")
    assert {
        "postgres_password",
        "agentflow_database_url",
        "agentflow_auth_signing_key",
        "agentflow_local_users",
        "agentflow_billing_webhook_secret",
        "agentflow_encryption_keys",
    } <= set(config["secrets"])
    for name in ["api", "worker", "migrate"]:
        env = services[name]["environment"]
        assert env["AGENTFLOW_SECRETS_DIR"] == "/run/secrets"
        for forbidden in [
            "AGENTFLOW_AUTH_SIGNING_KEY",
            "AGENTFLOW_DATABASE_URL",
            "AGENTFLOW_ENCRYPTION_KEYS",
            "AGENTFLOW_BILLING_WEBHOOK_SECRET",
            "AGENTFLOW_LOCAL_USERS",
            "POSTGRES_PASSWORD",
        ]:
            assert forbidden not in env, f"{name} gets {forbidden} from the environment"
    assert services["postgres"]["environment"]["POSTGRES_PASSWORD_FILE"].startswith("/run/secrets/")
    assert not services["postgres"]["environment"].get("POSTGRES_PASSWORD")


def test_production_mode_and_provider_are_forced_for_the_application(
    services: dict[str, Any],
) -> None:
    for name in ["api", "worker", "migrate"]:
        assert services[name]["environment"]["AGENTFLOW_ENVIRONMENT"] == "production"
    assert services["api"]["environment"]["AGENTFLOW_AUTH_PROVIDER"] == "local"
    assert services["api"]["environment"]["AGENTFLOW_HSTS_ENABLED"] == "true"
    assert services["web"]["environment"]["COOKIE_SECURE"] == "true"


def test_migrations_run_as_a_job_before_the_api_and_the_worker(services: dict[str, Any]) -> None:
    for name in ["api", "worker"]:
        assert (
            services[name]["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
        )
    assert services["migrate"]["command"] == ["alembic", "upgrade", "head"]
    assert services["migrate"]["image"] == services["api"]["image"]


def test_the_proxy_waits_for_the_services_it_routes_to(services: dict[str, Any]) -> None:
    for dep in ["web", "api"]:
        assert services["proxy"]["depends_on"][dep]["condition"] == "service_healthy"


def test_writable_scratch_space_is_tmpfs_not_the_image_filesystem(services: dict[str, Any]) -> None:
    for name in ["api", "worker", "web", "postgres", "redis", "temporal", "proxy"]:
        targets = [entry.split(":")[0] for entry in services[name].get("tmpfs", [])]
        assert "/tmp" in targets, name


def test_the_production_env_example_contains_no_secret_values() -> None:
    text = (REPO_ROOT / ".env.prod.example").read_text()
    for line in text.splitlines():
        if line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        if re.search(r"PASSWORD|SECRET|TOKEN|KEY|CREDENTIAL", key, re.IGNORECASE):
            assert value == "" or key.endswith("_FILE"), f"{key} must have no value"
    assert "agentflow_dev_only" not in text


def test_production_secrets_directory_is_git_ignored() -> None:
    ignore = (REPO_ROOT / ".gitignore").read_text().splitlines()
    assert "secrets/" in ignore and ".env.*" in ignore and "!.env.prod.example" in ignore


def test_the_proxy_terminates_tls_with_the_internal_ca_and_sets_hsts() -> None:
    caddyfile = Path(REPO_ROOT / "infrastructure" / "proxy" / "Caddyfile").read_text()

    assert "tls internal" in caddyfile
    assert "Strict-Transport-Security" in caddyfile
    assert "auto_https disable_redirects" in caddyfile
    assert "max_size" in caddyfile


def test_the_ci_workflow_runs_the_same_single_command() -> None:
    workflow = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text()
    makefile = (REPO_ROOT / "Makefile").read_text()

    assert re.search(r"^\s+run: make ci$", workflow, re.MULTILINE)
    assert re.search(r"^ci:", makefile, re.MULTILINE)
    for gate in ["lint", "typecheck", "cycles", "ci-test", "build", "security", "prod-images"]:
        assert re.search(rf"^ci:.*\b{gate}\b", makefile, re.MULTILINE), gate


PIP_IGNORE = re.compile(r"^\S+\s+reason: .{8,}\s+owner: \S+.*\s+expires: (\d{4}-\d{2}-\d{2})\s*$")
TRIVY_IGNORE = re.compile(r"^\S+ exp:(\d{4}-\d{2}-\d{2})$")


def _check_expiry(name: str, line: str, value: str) -> None:
    today = dt.date.today()
    expires = dt.date.fromisoformat(value)
    assert expires >= today, f"{name}: expired ignore, fix or renew it: {line!r}"
    assert (expires - today).days <= 90, f"{name}: expiry more than 90 days away: {line!r}"


def test_every_pip_audit_ignore_has_a_reason_an_owner_and_a_near_expiry() -> None:
    name = "security/pip-audit-ignore.txt"
    for line in (REPO_ROOT / name).read_text().splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = PIP_IGNORE.match(line)
        assert match, f"{name}: ignore without reason/owner/expiry: {line!r}"
        _check_expiry(name, line, match.group(1))


def test_every_trivy_ignore_has_an_expiry_and_a_commented_reason_and_owner() -> None:
    lines = (REPO_ROOT / ".trivyignore").read_text().splitlines()
    for index, line in enumerate(lines):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = TRIVY_IGNORE.match(line)
        assert match, f".trivyignore: expected '<id> exp:<date>': {line!r}"
        _check_expiry(".trivyignore", line, match.group(1))
        comment = lines[index - 1] if index else ""
        assert "reason:" in comment and "owner:" in comment, f"no reason/owner above {line!r}"


def test_the_scan_scripts_are_pinned_and_report_blocked_instead_of_passing() -> None:
    for script in ("security.sh", "scan_images.sh"):
        text = (REPO_ROOT / "infrastructure" / "ci" / script).read_text()
        assert re.search(r"@sha256:[0-9a-f]{64}", text), f"{script}: container tools need digests"
        assert "exit 2" in text or "BLOCKED" in text
        assert ":latest" not in text
    assert "pip-audit==" in (REPO_ROOT / "infrastructure" / "ci" / "security.sh").read_text()
