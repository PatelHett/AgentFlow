"""ADR-023: the optional Ollama service. Rendered-config checks only (needs the docker CLI, never
a daemon); nothing is pulled or started."""

import json
from typing import Any

from helpers import BASE, DEV, PROD, compose, rendered_config


def with_profile(files: tuple[Any, ...]) -> dict[str, Any]:
    result = compose("--profile", "local-llm", "config", "--format", "json", files=files)
    config: dict[str, Any] = json.loads(result.stdout)
    return config


def test_make_up_does_not_start_ollama_by_default() -> None:
    for files in ((BASE, DEV), (BASE, PROD)):
        assert "ollama" not in rendered_config(files)["services"]


def test_the_local_llm_profile_adds_a_healthy_unpublished_ollama_with_a_memory_limit() -> None:
    for files in ((BASE, DEV), (BASE, PROD)):
        ollama = with_profile(files)["services"]["ollama"]

        assert ollama["profiles"] == ["local-llm"]
        assert not ollama.get("ports"), "Ollama has no authentication: it must never be published"
        assert ollama["healthcheck"]["test"]
        assert ollama["mem_limit"] == str(8 * 1024**3)  # 8 GiB by default
        assert any(
            m["type"] == "volume" and m["target"] == "/root/.ollama" for m in ollama["volumes"]
        )


def test_the_worker_and_api_reach_ollama_by_service_name() -> None:
    services = with_profile((BASE, DEV))["services"]

    for name in ("worker", "api"):
        assert services[name]["environment"]["AGENTFLOW_OLLAMA_BASE_URL"] == "http://ollama:11434"
