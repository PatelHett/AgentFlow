"""Seam 1: generation behaviour through WorkflowGenerator.generate (mocked model, no network)."""

import json
from typing import Any

import pytest

from agentflow_llm import MockProvider
from workflow_generator import WorkflowGenerator
from workflow_schema import WorkflowGraph

REGISTERED_TYPES = {
    "trigger.manual",
    "trigger.schedule",
    "action.http",
    "action.transform",
    "approval.human",
    "condition.branch",
    "agent.llm",
}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def node(
    node_id: str, type_: str, config: dict[str, Any], why: str = "Does the step."
) -> dict[str, Any]:
    return {
        "id": node_id,
        "type": type_,
        "label": node_id.title(),
        "explanation": why,
        "config": config,
    }


def reply(
    nodes: list[dict[str, Any]],
    edges: list[tuple[str, str]] | None = None,
    warnings: list[dict[str, str]] | None = None,
    questions: list[str] | None = None,
) -> str:
    return json.dumps(
        {
            "nodes": nodes,
            "edges": [{"source": s, "target": t} for s, t in edges or []],
            "warnings": warnings or [],
            "clarification_questions": questions or [],
        }
    )


def scripted(text: str) -> MockProvider:
    provider = MockProvider()
    provider.enqueue(text)
    return provider


DAILY_SUMMARY = reply(
    [
        node("daily", "trigger.schedule", {"cron": "0 9 * * *", "timezone": "UTC"}, "Runs at 9."),
        node("fetch", "action.http", {"method": "GET", "url": "https://example.com/stats"}),
        node("summarize", "agent.llm", {"prompt": "Summarize the stats."}, "Writes a summary."),
    ],
    [("daily", "fetch"), ("fetch", "summarize")],
)


@pytest.mark.anyio
async def test_a_description_becomes_a_valid_proposal_with_only_registered_node_types() -> None:
    generator = WorkflowGenerator(scripted(DAILY_SUMMARY))

    proposal = await generator.generate("Every morning at 9 fetch our stats and summarize them")

    assert proposal.validation.valid
    assert {n["type"] for n in proposal.graph["nodes"]} <= REGISTERED_TYPES
    assert [n["type"] for n in proposal.graph["nodes"]] == [
        "trigger.schedule",
        "action.http",
        "agent.llm",
    ]
    assert [(e["source"], e["target"]) for e in proposal.graph["edges"]] == [
        ("daily", "fetch"),
        ("fetch", "summarize"),
    ]
    # the proposal is a canonical ADR-005 graph, so the editor can load it unchanged
    WorkflowGraph.model_validate(proposal.graph)


@pytest.mark.anyio
async def test_every_node_is_explained_in_one_sentence() -> None:
    generator = WorkflowGenerator(scripted(DAILY_SUMMARY))

    proposal = await generator.generate("Every morning at 9 fetch our stats and summarize them")

    assert {e.node_id: e.explanation for e in proposal.explanations} == {
        "daily": "Runs at 9.",
        "fetch": "Does the step.",
        "summarize": "Writes a summary.",
    }


@pytest.mark.anyio
async def test_branching_requests_keep_the_branch_handles() -> None:
    text = json.dumps(
        {
            "nodes": [
                node("start", "trigger.manual", {}),
                node("big", "condition.branch", {"expression": "payload.amount > 100"}),
                node("ask", "approval.human", {"prompt": "Approve this payment?"}),
            ],
            "edges": [
                {"source": "start", "target": "big"},
                {"source": "big", "target": "ask", "source_handle": "true"},
            ],
            "warnings": [],
            "clarification_questions": [],
        }
    )

    proposal = await WorkflowGenerator(scripted(text)).generate("Ask me to approve big payments")

    assert proposal.validation.valid
    assert proposal.graph["edges"][1]["source_handle"] == "true"


@pytest.mark.anyio
async def test_an_ambiguous_request_returns_clarification_questions() -> None:
    text = reply([], questions=["Which tool should I notify?", "How often should it run?"])

    proposal = await WorkflowGenerator(scripted(text)).generate("Keep me posted on stuff")

    assert proposal.clarification_questions == [
        "Which tool should I notify?",
        "How often should it run?",
    ]
    assert proposal.graph["nodes"] == []


@pytest.mark.anyio
async def test_an_unsupported_integration_produces_a_warning_not_an_invented_node() -> None:
    text = reply(
        [node("start", "trigger.manual", {})],
        warnings=[
            {
                "kind": "unsupported_integration",
                "message": "There is no email-fetch node type yet, so reading mail is impossible.",
            }
        ],
    )

    proposal = await WorkflowGenerator(scripted(text)).generate("Read my emails and tell me")

    assert [w.kind for w in proposal.warnings] == ["unsupported_integration"]
    assert "email" in proposal.warnings[0].message
    assert [n["type"] for n in proposal.graph["nodes"]] == ["trigger.manual"]


@pytest.mark.anyio
async def test_unsupported_integrations_are_warned_about_even_if_the_model_stays_silent() -> None:
    text = reply([node("start", "trigger.manual", {})])

    proposal = await WorkflowGenerator(scripted(text)).generate("Fetch my Gmail inbox every hour")

    assert [w.kind for w in proposal.warnings] == ["unsupported_integration"]
    assert "gmail" in proposal.warnings[0].message.lower()


@pytest.mark.anyio
async def test_the_validation_report_is_deterministic_and_independent_of_the_model() -> None:
    # The model claims everything is fine, but the graph has no trigger: the engine says so.
    text = reply([node("only", "action.transform", {"expression": "payload"})])

    proposal = await WorkflowGenerator(scripted(text)).generate("Transform something")

    assert not proposal.validation.valid
    assert "MISSING_TRIGGER" in {i.code.value for i in proposal.validation.issues}


@pytest.mark.anyio
async def test_the_proposal_is_laid_out_left_to_right_without_overlap() -> None:
    proposal = await WorkflowGenerator(scripted(DAILY_SUMMARY)).generate("Daily stats summary")

    positions = [
        (n["metadata"]["position"]["x"], n["metadata"]["position"]["y"])
        for n in proposal.graph["nodes"]
    ]
    assert len(set(positions)) == 3
    assert positions[0][0] < positions[1][0] < positions[2][0]
