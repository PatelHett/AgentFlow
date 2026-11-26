"""Built-in Templates (ADR-029): versioned JSON files in the repository, in the Bundle format.

Layout: ``builtin_templates/<slug>/<template_version>.json``, each file an envelope
``{"template": {...}, "bundle": {<ADR-030 Bundle>}}``. Old versions stay so clones can be traced.
The catalog only reads files; the Bundle inside is checked by the same pipeline as an import when
it is cloned, and by a test for every shipped file.

``python -m app.services.template_catalog seal`` recomputes the integrity hash of every file after
an edit.
"""

import json
import re
import sys
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from agentflow_tools import ToolRegistry
from app.schemas.bundles import TemplateMeta
from app.services.bundle_format import BundleError, seal

DEFAULT_ROOT = Path(__file__).resolve().parents[1] / "builtin_templates"
MAX_FILE_BYTES = 256 * 1024
_VERSION_FILE = re.compile(r"^([1-9][0-9]*)\.json$")


class _Envelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template: TemplateMeta
    bundle: dict[str, Any]


@dataclass(frozen=True)
class BuiltinTemplate:
    meta: TemplateMeta
    bundle: dict[str, Any]


def corrupt() -> BundleError:
    return BundleError(500, "template_corrupt", "This Template is unavailable")


def load_file(path: Path) -> BuiltinTemplate:
    """One envelope file; its slug and version must match its location."""
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            raise corrupt()
        envelope = _Envelope.model_validate(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, ValidationError):
        raise corrupt() from None
    match = _VERSION_FILE.match(path.name)
    meta = envelope.template
    if (
        match is None
        or int(match.group(1)) != meta.template_version
        or path.parent.name != meta.slug
    ):
        raise corrupt()
    return BuiltinTemplate(meta=meta, bundle=envelope.bundle)


class BuiltinCatalog:
    def __init__(self, root: Path = DEFAULT_ROOT) -> None:
        self._root = root

    def files(self) -> list[Path]:
        return sorted(self._root.glob("*/*.json")) if self._root.is_dir() else []

    @cached_property
    def _all(self) -> dict[str, dict[int, Path]]:
        found: dict[str, dict[int, Path]] = {}
        for path in self.files():
            match = _VERSION_FILE.match(path.name)
            if match:
                found.setdefault(path.parent.name, {})[int(match.group(1))] = path
        return found

    def get(self, slug: str, version: int | None = None) -> BuiltinTemplate:
        versions = self._all.get(slug)
        if not versions:
            raise BundleError(404, "template_not_found", "not found")
        number = version if version is not None else max(versions)
        if number not in versions:
            raise BundleError(404, "template_not_found", "not found")
        return load_file(versions[number])

    def latest_version(self, slug: str) -> int | None:
        versions = self._all.get(slug)
        return max(versions) if versions else None

    def listed(self, registry: ToolRegistry) -> list[BuiltinTemplate]:
        """The newest version of every Template whose dependencies are built: a Template that
        needs a Tool this server does not register is not listed (ADR-029)."""
        known = set(registry.names())
        shown = []
        for slug in sorted(self._all):
            try:
                template = self.get(slug)
            except BundleError:
                continue  # a corrupt file is logged by CI before release, never listed
            if set(template.meta.requires.tools) <= known:
                shown.append(template)
        return shown


def seal_all(root: Path = DEFAULT_ROOT) -> None:
    for path in sorted(root.glob("*/*.json")):
        envelope = json.loads(path.read_text(encoding="utf-8"))
        envelope["bundle"] = seal(envelope["bundle"])
        path.write_text(json.dumps(envelope, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    if sys.argv[1:] != ["seal"]:
        raise SystemExit("usage: python -m app.services.template_catalog seal")
    seal_all()
