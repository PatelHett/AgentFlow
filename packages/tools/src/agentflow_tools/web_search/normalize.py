"""Result clean-up (ADR-021): URL-normalising de-duplication, scheme and length filters, caps."""

import re
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from agentflow_tools.web_search.model import SearchResult

MAX_URL_LENGTH = 2048
MAX_TITLE_LENGTH = 200
MAX_SNIPPET_LENGTH = 500

_TRACKING_PARAMS = frozenset(
    {"fbclid", "gclid", "dclid", "msclkid", "igshid", "mc_cid", "mc_eid", "yclid"}
)
_DEFAULT_PORTS = {"http": 80, "https": 443}
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def normalize_url(url: str) -> str | None:
    """The de-duplication key of a URL, or None when it is not an acceptable http(s) URL."""
    if len(url) > MAX_URL_LENGTH:
        return None
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if scheme not in _DEFAULT_PORTS or not host:
        return None
    netloc = f"[{host}]" if ":" in host else host
    if port is not None and port != _DEFAULT_PORTS[scheme]:
        netloc = f"{netloc}:{port}"
    query = sorted(
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS
    )
    path = parts.path.rstrip("/")
    return urlunsplit((scheme, netloc, path, urlencode(query), ""))


def _text(value: str, limit: int) -> tuple[str, bool]:
    cleaned = " ".join(_CONTROL.sub("", value).split())
    if len(cleaned) > limit:
        return cleaned[: limit - 1] + "…", True
    return cleaned, False


@dataclass(frozen=True)
class CleanedResults:
    results: list[SearchResult]
    truncated: bool


def clean_results(results: list[SearchResult], max_results: int) -> CleanedResults:
    """Drop non-http(s) and overlong URLs, merge duplicates (the first one wins and the other
    engines are recorded), cap text lengths and the number of results."""
    merged: dict[str, SearchResult] = {}
    truncated = False
    for result in results:
        key = normalize_url(result.url)
        if key is None:
            continue
        existing = merged.get(key)
        if existing is not None:
            for engine in result.source_engine:
                if engine not in existing.source_engine:
                    existing.source_engine.append(engine)
            continue
        title, cut_title = _text(result.title, MAX_TITLE_LENGTH)
        snippet, cut_snippet = _text(result.snippet, MAX_SNIPPET_LENGTH)
        truncated = truncated or cut_title or cut_snippet
        merged[key] = result.model_copy(
            update={"title": title, "snippet": snippet, "source_engine": list(result.source_engine)}
        )
    unique = list(merged.values())
    return CleanedResults(unique[:max_results], truncated or len(unique) > max_results)
