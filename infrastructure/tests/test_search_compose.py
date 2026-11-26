"""ADR-021 contract tests over the rendered compose config of the opt-in `searxng` service.

No daemon needed. The service is in the `search` profile, so `make up` never starts it.
"""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from helpers import BASE, DEV, PROD, REPO_ROOT, compose, rendered_config

IMAGE_TAG = re.compile(r"^[\w./-]+:\d[\w.-]+$")
IMAGE_PIN = re.compile(r"^[\w./-]+:[\w.-]+@sha256:[0-9a-f]{64}$")


def render(files: tuple[Path, ...], env_file: Path | None, *, profile: bool) -> dict[str, Any]:
    args = ["--profile", "search"] if profile else []
    result = compose(*args, "config", "--format", "json", files=files, env_file=env_file)
    config: dict[str, Any] = json.loads(result.stdout)
    return config


@pytest.fixture(scope="module", params=["dev", "prod"])
def search_config(request: pytest.FixtureRequest) -> dict[str, Any]:
    if request.param == "dev":
        return render((BASE, DEV), REPO_ROOT / ".env.example", profile=True)
    return render((BASE, PROD), REPO_ROOT / ".env.prod.example", profile=True)


def test_searxng_is_opt_in_and_absent_from_the_default_stack() -> None:
    assert "searxng" not in rendered_config((BASE, DEV))["services"]
    assert "searxng" in render((BASE, DEV), REPO_ROOT / ".env.example", profile=True)["services"]


def test_the_searxng_service_publishes_no_port(search_config: dict[str, Any]) -> None:
    searxng = search_config["services"]["searxng"]

    assert not searxng.get("ports")
    assert not searxng.get("expose") or searxng["expose"] == ["8080"]
    assert all(
        "searxng" not in str(svc.get("ports", "")) for svc in search_config["services"].values()
    )


def test_searxng_shares_a_network_with_the_worker_and_nothing_else(
    search_config: dict[str, Any],
) -> None:
    services = search_config["services"]

    assert set(services["searxng"]["networks"]) == {"search"}
    sharing = {n for n, s in services.items() if "search" in s.get("networks", {})}
    assert sharing == {"searxng", "worker"}  # not Postgres, Redis, Temporal, the API or the web app
    assert services["worker"]["environment"]["AGENTFLOW_SEARXNG_URL"] == "http://searxng:8080"


def test_searxng_is_hardened_and_has_a_health_check(search_config: dict[str, Any]) -> None:
    searxng = search_config["services"]["searxng"]

    assert searxng["read_only"] is True
    assert searxng["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in searxng["security_opt"]
    assert searxng["user"] == "977:977"
    assert searxng["healthcheck"]["test"]
    config_mounts = [v for v in searxng["volumes"] if v["target"] == "/etc/searxng/settings.yml"]
    assert [m["read_only"] for m in config_mounts] == [True]


def test_the_searxng_image_is_pinned(search_config: dict[str, Any]) -> None:
    image = search_config["services"]["searxng"]["image"]

    assert not image.endswith(":latest")
    assert IMAGE_PIN.match(image) or IMAGE_TAG.match(image), image


def test_the_production_searxng_image_is_pinned_by_digest() -> None:
    config = render((BASE, PROD), REPO_ROOT / ".env.prod.example", profile=True)

    assert IMAGE_PIN.match(config["services"]["searxng"]["image"])


def test_the_searxng_secret_comes_from_the_environment_not_the_files() -> None:
    settings = (REPO_ROOT / "infrastructure" / "searxng" / "settings.yml").read_text()
    config = render((BASE, DEV), REPO_ROOT / ".env.example", profile=True)

    assert config["services"]["searxng"]["environment"]["SEARXNG_SECRET"] == ""
    assert 'secret_key: "ultrasecretkey"' in settings  # SearXNG's refuse-to-start placeholder
    assert not re.search(r"^SEARXNG_SECRET=.+", (REPO_ROOT / ".env.example").read_text(), re.M)


def test_the_searxng_settings_enable_json_and_a_fixed_engine_list() -> None:
    settings = (REPO_ROOT / "infrastructure" / "searxng" / "settings.yml").read_text()

    assert re.search(r"formats:\s*\n\s*- json\s*\n", settings)
    assert "keep_only:" in settings
    assert "limiter: false" in settings
    assert "debug: false" in settings
