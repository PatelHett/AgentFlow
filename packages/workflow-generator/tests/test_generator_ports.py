"""Generated graphs carry the canonical port contract, so the editor opens them without errors.

The graphs produced for the evaluation dataset are committed as shared fixtures
(``packages/workflow-schema/fixtures/generated``); the editor's vitest suite loads every one and
checks each edge with ``checkConnection``. Refresh them with ``UPDATE_GENERATED_FIXTURES=1``.
"""

import json
import os
from pathlib import Path
from typing import Any

import pytest

from agentflow_llm import MockProvider
from workflow_generator import WorkflowGenerator
from workflow_generator.evaluation.dataset import DATASET
from workflow_schema import PortField
from workflow_schema.ports import port_contract

FIXTURES = (
    Path(__file__).resolve().parents[2] / "workflow-schema" / "fixtures" / "generated"
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _ports(fields: tuple[PortField, ...]) -> list[dict[str, Any]]:
    return [p.model_dump(mode="json") for p in fields]


async def _generate(mock_response: str) -> dict[str, Any]:
    provider = MockProvider()
    provider.enqueue(mock_response)
    return (await WorkflowGenerator(provider).generate("request")).graph


CASES = [c for c in DATASET if not (c.expect_rejected or c.expects_clarification)]


@pytest.mark.anyio
@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
async def test_generated_nodes_carry_the_canonical_port_contract(case: Any) -> None:
    graph = await _generate(case.mock_response)

    for node in graph["nodes"]:
        contract = port_contract(node["type"])
        assert node["inputs"] == _ports(contract.inputs)
        assert node["outputs"] == _ports(contract.outputs)


@pytest.mark.anyio
async def test_generated_graphs_match_the_committed_editor_fixtures() -> None:
    update = os.environ.get("UPDATE_GENERATED_FIXTURES") == "1"
    FIXTURES.mkdir(parents=True, exist_ok=True)
    expected = {}
    for case in CASES:
        graph = await _generate(case.mock_response)
        if graph["nodes"]:
            expected[f"{case.id}.json"] = json.dumps(graph, indent=2, sort_keys=True) + "\n"
    if update:
        for stale in FIXTURES.glob("*.json"):
            stale.unlink()
        for name, text in expected.items():
            (FIXTURES / name).write_text(text)
    assert {p.name: p.read_text() for p in FIXTURES.glob("*.json")} == expected, (
        "stale generated fixtures: run with UPDATE_GENERATED_FIXTURES=1"
    )
