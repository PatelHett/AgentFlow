"""Seam 2: shared fixtures conform to the committed, published JSON Schema (ADR-005)."""

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from workflow_schema.generate import SCHEMA_PATH, build_schema

FIXTURES = Path(__file__).resolve().parents[2] / "workflow-schema" / "fixtures"


def _fixtures(kind: str) -> list[Path]:
    return sorted((FIXTURES / kind).glob("*.json"))


def _validator() -> Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text())
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def test_committed_schema_matches_models() -> None:
    assert json.loads(SCHEMA_PATH.read_text()) == build_schema(), (
        "workflow.schema.json is stale: run `make schema`"
    )


@pytest.mark.parametrize("path", _fixtures("valid"), ids=lambda p: p.stem)
def test_valid_fixture_conforms(path: Path) -> None:
    assert _validator().is_valid(json.loads(path.read_text()))


@pytest.mark.parametrize("path", _fixtures("invalid/structural"), ids=lambda p: p.stem)
def test_structurally_invalid_fixture_does_not_conform(path: Path) -> None:
    assert not _validator().is_valid(json.loads(path.read_text()))
