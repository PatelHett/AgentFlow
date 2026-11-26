"""Shared helpers for infrastructure tests (stdlib only; shells out to the docker CLI)."""

import json
import os
import subprocess
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = REPO_ROOT / ".env.example"
BASE = REPO_ROOT / "docker-compose.yml"
DEV = REPO_ROOT / "docker-compose.dev.yml"
PROD = REPO_ROOT / "docker-compose.prod.yml"

# Prod requires a signing key; tests render config only and use a throwaway value.
TEST_ONLY_ENV = {"AGENTFLOW_AUTH_SIGNING_KEY": "infra-tests-throwaway-key"}
# Prod also requires the public origin; set only when rendering with the generic .env.example (the
# real stack test supplies its own through its env file, which a process variable would override).
CONFIG_ONLY_ENV = {"PUBLIC_ORIGIN": "https://localhost:8443"}


def compose(
    *args: str,
    files: tuple[Path, ...],
    project: str = "agentflow-test",
    env: dict[str, str] | None = None,
    env_file: Path | None = ENV_FILE,
    check: bool = True,
    timeout: int = 900,
) -> subprocess.CompletedProcess[str]:
    cmd = ["docker", "compose", "-p", project]
    if env_file is not None:
        cmd += ["--env-file", str(env_file)]
    for f in files:
        cmd += ["-f", str(f)]
    cmd += list(args)
    return subprocess.run(  # noqa: S603
        cmd,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=check,
        timeout=timeout,
        env={
            **os.environ,
            **TEST_ONLY_ENV,
            **(CONFIG_ONLY_ENV if env_file == ENV_FILE else {}),
            **(env or {}),
        },
    )


def rendered_config(files: tuple[Path, ...], env_file: Path | None = ENV_FILE) -> dict[str, Any]:
    result = compose("config", "--format", "json", files=files, env_file=env_file)
    config: dict[str, Any] = json.loads(result.stdout)
    return config
