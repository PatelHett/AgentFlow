"""Pure Bundle mechanics (ADR-030): strict parsing, canonical form and hash, limits, secret
detection, derived Tool names, Connection stripping. No database, no network, nothing executed.

The integrity hash detects damage, not forgery: there is no signing in v1.
"""

import copy
import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any

from app.schemas.bundles import BUNDLE_SCHEMA_VERSION, BundleIssue

MAX_BUNDLE_BYTES = 1_048_576
MAX_NODES = 100
MAX_EDGES = 400
MAX_AGENTS = 20
MAX_DEPTH = 32
MAX_STRING_BYTES = 64 * 1024
SUPPORTED_MAJOR = BUNDLE_SCHEMA_VERSION.split(".")[0]


class BundleError(Exception):
    """A typed refusal. ``code`` and ``status_code`` come from the ADR-030 failure table; the
    body carries paths and codes, never Bundle content."""

    def __init__(
        self,
        status_code: int,
        code: str,
        detail: str,
        *,
        issues: list[BundleIssue] | None = None,
        extra: dict[str, Any] | None = None,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(code)
        self.status_code = status_code
        self.code = code
        self.detail = detail
        self.issues = issues or []
        self.extra = extra or {}
        self.retry_after = retry_after


# -- strict parse --------------------------------------------------------------------------------


def _reject_constant(name: str) -> Any:  # noqa: ANN401
    raise ValueError(f"non-finite number {name}")


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _depth_exceeds(raw: bytes, limit: int) -> bool:
    """Bracket nesting, scanned without recursion so a hostile file cannot exhaust the stack."""
    depth, in_string, escaped = 0, False, False
    for byte in raw:
        if in_string:
            if escaped:
                escaped = False
            elif byte == 0x5C:
                escaped = True
            elif byte == 0x22:
                in_string = False
        elif byte == 0x22:
            in_string = True
        elif byte in (0x5B, 0x7B):
            depth += 1
            if depth > limit:
                return True
        elif byte in (0x5D, 0x7D):
            depth -= 1
    return False


def parse_strict(raw: bytes) -> dict[str, Any]:
    """Size, depth, then strict JSON (no duplicate keys, no NaN or Infinity)."""
    if len(raw) > MAX_BUNDLE_BYTES:
        raise BundleError(
            413,
            "bundle_too_large",
            "the file is larger than the limit",
            extra={"limit_bytes": MAX_BUNDLE_BYTES, "size_bytes": len(raw)},
        )
    malformed = BundleError(400, "bundle_malformed", "This file is not a valid Bundle")
    if _depth_exceeds(raw, MAX_DEPTH):
        raise malformed
    try:
        parsed = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_no_duplicates,
            parse_constant=_reject_constant,
        )
    except (ValueError, RecursionError):
        raise malformed from None
    if not isinstance(parsed, dict):
        raise malformed
    return parsed


def check_version(parsed: Mapping[str, Any]) -> None:
    version = parsed.get("bundle_schema_version")
    if not isinstance(version, str) or version.split(".")[0] != SUPPORTED_MAJOR:
        raise BundleError(
            422,
            "bundle_version_unsupported",
            "this bundle schema version is not supported",
            extra={"supported": [BUNDLE_SCHEMA_VERSION]},
        )


# -- limits ----------------------------------------------------------------------------------


def _long_string(value: Any) -> bool:  # noqa: ANN401
    if isinstance(value, str):
        return len(value.encode()) > MAX_STRING_BYTES
    if isinstance(value, dict):
        return any(_long_string(v) for v in value.values())
    if isinstance(value, list):
        return any(_long_string(v) for v in value)
    return False


def check_limits(bundle: Mapping[str, Any]) -> None:
    """Counts first, then string sizes: a hostile Bundle costs little."""
    definition = bundle.get("workflow", {}).get("definition", {})
    nodes = definition.get("nodes") if isinstance(definition, dict) else None
    edges = definition.get("edges") if isinstance(definition, dict) else None
    agents = bundle.get("agents")
    counted = (
        ("nodes", nodes, MAX_NODES),
        ("edges", edges, MAX_EDGES),
        ("agents", agents, MAX_AGENTS),
    )
    for name, items, maximum in counted:
        if isinstance(items, list) and len(items) > maximum:
            raise BundleError(
                422,
                "bundle_limit_exceeded",
                f"too many {name}",
                extra={"limit": name, "count": len(items), "maximum": maximum},
            )
    if _long_string(bundle):
        raise BundleError(
            422,
            "bundle_limit_exceeded",
            "a text value is too long",
            extra={"limit": "string_bytes", "maximum": MAX_STRING_BYTES},
        )


# -- canonical form and integrity ----------------------------------------------------------------


def canonical_bytes(bundle_without_integrity: Mapping[str, Any]) -> bytes:
    """UTF-8, object keys sorted, no insignificant whitespace."""
    text = json.dumps(
        bundle_without_integrity, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return text.encode("utf-8")


def bundle_hash(bundle: Mapping[str, Any]) -> str:
    body = {k: v for k, v in bundle.items() if k != "integrity"}
    return hashlib.sha256(canonical_bytes(body)).hexdigest()


def seal(bundle_without_integrity: Mapping[str, Any]) -> dict[str, Any]:
    body = {k: v for k, v in bundle_without_integrity.items() if k != "integrity"}
    return {**body, "integrity": {"algorithm": "sha256", "hash": bundle_hash(body)}}


def check_integrity(bundle: Mapping[str, Any]) -> None:
    declared = bundle.get("integrity", {}).get("hash")
    if declared != bundle_hash(bundle):
        raise BundleError(
            422,
            "bundle_integrity_mismatch",
            "The file was changed or damaged after export",
        )


# -- content helpers -----------------------------------------------------------------------------


def nodes_of(definition: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every Node, including those inside a For-Each body (ADR-024), as the same dict objects."""
    raw = definition.get("nodes")
    found = [n for n in raw if isinstance(n, dict)] if isinstance(raw, list) else []
    for node in list(found):
        config = node.get("config")
        body = config.get("body") if isinstance(config, dict) else None
        if node.get("type") == "control.for_each" and isinstance(body, dict):
            found.extend(nodes_of(body))
    return found


def agent_refs(node: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The dicts of an ``agent.run`` Node that name an Agent Version: its config and, when it has
    one, its Evaluator (ADR-027)."""
    config = node.get("config")
    if node.get("type") != "agent.run" or not isinstance(config, dict):
        return []
    evaluator = config.get("evaluator")
    return [config, evaluator] if isinstance(evaluator, dict) else [config]


def derive_tools(bundle: Mapping[str, Any]) -> list[str]:
    """Every Tool named by an ``action.tool`` Node or an Agent's Tool list: sorted, unique."""
    found: set[str] = set()
    for node in nodes_of(bundle["workflow"]["definition"]):
        config = node.get("config")
        if node.get("type") == "action.tool" and isinstance(config, dict):
            name = config.get("tool")
            if isinstance(name, str):
                found.add(name)
    for agent in bundle["agents"]:
        found.update(t for t in agent["config"]["tools"] if isinstance(t, str))
    return sorted(found)


def strip_connection_ids(definition: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """A copy with every ``connection_id`` set to null, and the ids of Nodes that had one."""
    copied = copy.deepcopy(dict(definition))
    removed: list[str] = []
    for node in nodes_of(copied):
        config = node.get("config")
        if isinstance(config, dict) and "connection_id" in config:
            if config["connection_id"] is not None:
                removed.append(str(node.get("id")))
            config["connection_id"] = None
    return copied, removed


# -- secret detection (best effort, not a guarantee) --------------------------------------------

_SECRET_VALUES = re.compile(
    r"sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{30,}|xox[abprs]-[A-Za-z0-9-]{10,}"
    r"|AIza[0-9A-Za-z_-]{30,}|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+"
    r"|[Bb]earer\s+[A-Za-z0-9._~+/=-]{20,}"
    r"|[a-z][a-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@"
)
_SECRET_KEYS = re.compile(r"(authorization|api[_-]?key|secret|passw(or)?d|token)", re.IGNORECASE)


def find_secret(value: Any, path: str = "") -> str | None:  # noqa: ANN401
    """The path of the first detectable secret, never its value."""
    if isinstance(value, str):
        return path if _SECRET_VALUES.search(value) else None
    if isinstance(value, dict):
        for key, item in value.items():
            here = f"{path}.{key}" if path else str(key)
            if (
                isinstance(item, str)
                and item.strip()
                and _SECRET_KEYS.search(str(key))
                and "{{" not in item
            ):
                return here
            found = find_secret(item, here)
            if found:
                return found
    if isinstance(value, list):
        for index, item in enumerate(value):
            found = find_secret(item, f"{path}[{index}]")
            if found:
                return found
    return None
