"""Seam 4: version snapshot immutability and valid version updates (ADR-005)."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from workflow_schema import (
    InvalidVersionUpdateError,
    WorkflowGraph,
    WorkflowVersion,
    validate_version_update,
)

FIXTURES = Path(__file__).resolve().parents[2] / "workflow-schema" / "fixtures" / "valid"
T0 = datetime(2026, 1, 1, tzinfo=UTC)
T1 = datetime(2026, 1, 2, tzinfo=UTC)


def _graph() -> WorkflowGraph:
    return WorkflowGraph.model_validate_json((FIXTURES / "linear.json").read_text())


def _version(
    version: int = 1, created_at: datetime = T0, workflow_id: str = "wf-1"
) -> WorkflowVersion:
    return WorkflowVersion(
        workflow_id=workflow_id, version=version, graph=_graph(), created_at=created_at
    )


def test_snapshot_fields_cannot_be_reassigned() -> None:
    snapshot = _version()
    with pytest.raises(ValidationError):
        snapshot.version = 2  # type: ignore[misc]


def test_snapshot_graph_cannot_be_mutated() -> None:
    snapshot = _version()
    with pytest.raises(ValidationError):
        snapshot.graph.nodes[0].metadata.label = "changed"  # type: ignore[misc]
    with pytest.raises(AttributeError):
        snapshot.graph.nodes.append(snapshot.graph.nodes[0])  # type: ignore[attr-defined]


def test_version_round_trips_through_json() -> None:
    snapshot = _version()
    assert WorkflowVersion.model_validate_json(snapshot.model_dump_json()) == snapshot


def test_next_sequential_version_is_accepted() -> None:
    validate_version_update(_version(1), _version(2, T1))


@pytest.mark.parametrize(
    "candidate",
    [
        _version(1, T1),  # same number: would overwrite a published snapshot
        _version(3, T1),  # skips a number
        _version(2, T0.replace(year=2025)),  # time goes backwards
        _version(2, T1, workflow_id="other"),  # different workflow
    ],
    ids=["same-version", "gap", "older-timestamp", "other-workflow"],
)
def test_invalid_version_update_is_rejected(candidate: WorkflowVersion) -> None:
    with pytest.raises(InvalidVersionUpdateError):
        validate_version_update(_version(1), candidate)
