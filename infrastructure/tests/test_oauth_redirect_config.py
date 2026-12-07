"""The Google OAuth redirect URI in the env examples must land on the web app's callback route.

The web app's connect route re-scopes the browser-binding cookie to its own callback route
(``/api/integrations/<provider>/callback``), which relays the code to the API. A redirect URI that
skips that route (the API's ``/integrations/...`` path) never carries the cookie, so the connection
fails, and the person sees raw API JSON instead of their connections page.
"""

import re
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from helpers import BASE, PROD, REPO_ROOT, rendered_config

WEB_CALLBACK_ROUTE = REPO_ROOT / "apps/web/app/api/integrations/[provider]/callback/route.ts"


def callback_path() -> str:
    """The path the in-app Google app settings derive (one source of truth)."""
    source = (REPO_ROOT / "apps/api/app/services/google_app.py").read_text()
    match = re.search(r'^CALLBACK_PATH = "([^"]+)"$', source, re.MULTILINE)
    assert match, "CALLBACK_PATH not found in google_app.py"
    return match.group(1)


def env_value(path: Path, key: str) -> str:
    for line in path.read_text().splitlines():
        if line.startswith(f"{key}="):
            return line.partition("=")[2]
    raise AssertionError(f"{key} missing from {path.name}")


def test_the_derived_callback_path_is_the_web_apps_route() -> None:
    assert callback_path() == "/api/integrations/gmail/callback"
    assert WEB_CALLBACK_ROUTE.exists()


@pytest.mark.parametrize(
    ("env_file", "web_origin"),
    [(".env.example", "http://localhost:3000"), (".env.prod.example", None)],
)
def test_env_examples_point_the_redirect_at_the_web_callback_route(
    env_file: str, web_origin: str | None
) -> None:
    path = REPO_ROOT / env_file
    redirect = env_value(path, "AGENTFLOW_GOOGLE_REDIRECT_URI")
    parts = urlsplit(redirect)

    assert parts.path == callback_path(), redirect
    origin = web_origin or env_value(path, "PUBLIC_ORIGIN")
    assert f"{parts.scheme}://{parts.netloc}" == origin, "the redirect must use the web origin"


def test_the_production_compose_default_matches_the_web_callback_route() -> None:
    compose = (REPO_ROOT / "docker-compose.prod.yml").read_text()
    match = re.search(
        r"AGENTFLOW_GOOGLE_REDIRECT_URI: \$\{AGENTFLOW_GOOGLE_REDIRECT_URI:-([^}]+)\}", compose
    )
    assert match, "the production compose file sets a default redirect URI"
    assert urlsplit(match.group(1)).path == callback_path()


def test_the_rendered_production_api_gets_the_web_callback_route() -> None:
    config = rendered_config((BASE, PROD), env_file=REPO_ROOT / ".env.prod.example")
    redirect = config["services"]["api"]["environment"]["AGENTFLOW_GOOGLE_REDIRECT_URI"]
    assert urlsplit(redirect).path == callback_path()
