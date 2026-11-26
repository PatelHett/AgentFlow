"""Production startup checks shared by the API and the worker (ADR-018).

Pure functions that answer "why is this secret unacceptable in production?" with a short reason
that never contains the value itself, so a refusal can be logged safely.
"""

from urllib.parse import unquote, urlsplit

MIN_SECRET_LENGTH = 32
MIN_DB_PASSWORD_LENGTH = 16
MIN_DISTINCT_CHARACTERS = 10

# Values (and fragments) that ship in .env.example, tests, docs or are universal placeholders.
_PLACEHOLDER_FRAGMENTS = (
    "dev_only",
    "dev-only",
    "dev-signing",
    "changeme",
    "change-me",
    "change_me",
    "placeholder",
    "example",
    "your-secret",
    "your_secret",
    "do-not-use",
    "not-a-secret",
    "insecure",
)
_COMMON_DB_PASSWORDS = frozenset({"", "postgres", "password", "agentflow", "admin", "root"})


def weak_secret_reason(value: str | None) -> str | None:
    """None if the secret is acceptable in production, else why it is not."""
    if not value:
        return "is empty"
    if len(value) < MIN_SECRET_LENGTH:
        return f"is shorter than {MIN_SECRET_LENGTH} characters"
    lowered = value.lower()
    if any(fragment in lowered for fragment in _PLACEHOLDER_FRAGMENTS):
        return "looks like a development or placeholder value"
    if len(set(value)) < MIN_DISTINCT_CHARACTERS:
        return "has too little variety to be random"
    if value.isdigit():
        return "is only digits"
    return None


def weak_database_url_reason(url: str | None) -> str | None:
    """None if the URL carries a production-grade password, else why it does not."""
    if not url:
        return "is empty"
    password = unquote(urlsplit(url).password or "")
    if password.lower() in _COMMON_DB_PASSWORDS:
        return "has no password or a well-known default password"
    lowered = password.lower()
    if any(fragment in lowered for fragment in _PLACEHOLDER_FRAGMENTS):
        return "uses a development or placeholder password"
    if len(password) < MIN_DB_PASSWORD_LENGTH:
        return f"has a password shorter than {MIN_DB_PASSWORD_LENGTH} characters"
    return None
