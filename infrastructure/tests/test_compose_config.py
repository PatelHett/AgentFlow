"""Contract tests over the *rendered* compose configuration (needs docker CLI, not a daemon)."""

import re
from pathlib import Path
from typing import Any

import pytest
from helpers import BASE, DEV, PROD, compose, rendered_config

INFRA_WITH_HEALTHCHECK = ["postgres", "redis", "temporal", "temporal-ui"]
APP_SERVICES = ["api", "web", "worker"]


@pytest.fixture(scope="module", params=["dev", "prod"])
def config(request: pytest.FixtureRequest) -> dict[str, Any]:
    files = (BASE, DEV) if request.param == "dev" else (BASE, PROD)
    return rendered_config(files)


def test_compose_files_validate() -> None:
    for files in ((BASE, DEV), (BASE, PROD)):
        assert compose("config", "--quiet", files=files).returncode == 0


def test_all_expected_services_exist(config: dict[str, Any]) -> None:
    expected = {*INFRA_WITH_HEALTHCHECK, *APP_SERVICES, "temporal-schema", "temporal-namespace"}
    assert expected <= set(config["services"])


@pytest.mark.parametrize("name", INFRA_WITH_HEALTHCHECK + APP_SERVICES)
def test_long_running_services_define_healthchecks(name: str, config: dict[str, Any]) -> None:
    assert config["services"][name].get("healthcheck", {}).get("test"), name


def test_services_wait_for_healthy_dependencies(config: dict[str, Any]) -> None:
    services = config["services"]

    def condition(svc: str, dep: str) -> str:
        return str(services[svc]["depends_on"][dep]["condition"])

    assert condition("temporal-schema", "postgres") == "service_healthy"
    assert condition("temporal", "temporal-schema") == "service_completed_successfully"
    assert condition("temporal-namespace", "temporal") == "service_healthy"
    assert condition("temporal-ui", "temporal") == "service_healthy"
    for app in APP_SERVICES:
        assert condition(app, "postgres") == "service_healthy"
        assert condition(app, "redis") == "service_healthy"
        assert condition(app, "temporal-namespace") == "service_completed_successfully"
    assert condition("web", "api") == "service_healthy"


@pytest.mark.parametrize(
    ("service", "target"),
    [("postgres", "/var/lib/postgresql/data"), ("redis", "/data")],
)
def test_stateful_services_use_named_volumes(
    service: str, target: str, config: dict[str, Any]
) -> None:
    mounts = config["services"][service]["volumes"]
    assert any(m["type"] == "volume" and m["target"] == target for m in mounts), service


def test_dev_publishes_only_localhost_ports() -> None:
    services = rendered_config((BASE, DEV))["services"]
    published = [(name, port) for name, svc in services.items() for port in svc.get("ports", [])]
    assert published, "dev should publish ports"
    assert all(port.get("host_ip") == "127.0.0.1" for _, port in published), published


def test_prod_does_not_publish_infrastructure_ports() -> None:
    services = rendered_config((BASE, PROD))["services"]
    for name in ["postgres", "redis", "temporal", "temporal-ui"]:
        assert not services[name].get("ports"), name


def test_prod_uses_production_build_targets_and_restart_policy() -> None:
    services = rendered_config((BASE, PROD))["services"]
    for app in APP_SERVICES:
        assert services[app]["build"]["target"] == "prod"
        assert services[app]["restart"] == "unless-stopped"


def test_dev_refuses_to_render_without_a_database_password() -> None:
    # Production reads the password from a Docker secret file instead (test_prod_compose.py).
    result = compose(
        "config",
        "--quiet",
        files=(BASE, DEV),
        env_file=None,
        check=False,
        env={"POSTGRES_USER": "agentflow", "POSTGRES_PASSWORD": ""},
    )
    assert result.returncode != 0
    assert "POSTGRES_PASSWORD" in result.stderr


SECRET_LINE = re.compile(
    # `*_FILE` variables hold the path of a Docker secret, not a value
    r"^\s*(?!secrets:)\w*(PASSWORD|SECRET|TOKEN|API_KEY)(?!\w*_FILE\b)\w*:[ \t]*(\S.*)$",
    re.IGNORECASE | re.MULTILINE,
)


@pytest.mark.parametrize("path", [BASE, DEV, PROD])
def test_secrets_are_never_literal_values_in_compose_files(path: Path) -> None:
    for key_value in SECRET_LINE.finditer(path.read_text()):
        value = key_value.group(2).strip().strip("\"'")
        # a reference to an environment variable or to the Docker secrets mount, never a value
        assert value.startswith(("${", "/run/secrets")), (
            f"{path.name}: literal secret-looking value: {key_value.group(0)}"
        )
