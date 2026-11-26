"""ADR-027 seam: the Evaluator setting of an `agent.run` node through validate()."""

from typing import Any

import pytest

from workflow_schema import IssueCode, Severity, WorkflowGraph
from workflow_validation import AgentVersionInfo, ValidationContext, validate

AGENT = "11111111-1111-1111-1111-111111111111"
JUDGE = "22222222-2222-2222-2222-222222222222"


def _payload() -> dict[str, Any]:
    return {"name": "payload", "type": "any", "required": True}


def node(node_id: str, type_: str, config: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "id": node_id,
        "type": type_,
        "category": type_.split(".")[0],
        "config": config or {},
        "inputs": [] if type_.startswith("trigger.") else [_payload()],
        "outputs": [] if type_ == "output" else [_payload()],
        "metadata": {"label": node_id, "description": None, "position": {"x": 0, "y": 0}},
        "execution": {"timeout_seconds": None, "max_attempts": 1, "retry_backoff_seconds": 0},
    }


def graph(nodes: list[dict[str, Any]], *edges: tuple[str, str]) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "nodes": nodes,
        "edges": [
            {"id": f"e{i}", "source": s, "target": t, "source_handle": None}
            for i, (s, t) in enumerate(edges)
        ],
    }


def evaluator(**changes: Any) -> dict[str, Any]:  # noqa: ANN401
    return {"agent_version_id": JUDGE, "rubric": "Be polite.", **changes}


def workflow(ev: dict[str, Any] | None = None, *, extra: list[dict[str, Any]] | None = None) -> Any:  # noqa: ANN401
    write = node("write", "agent.run", {"agent_version_id": AGENT, "evaluator": ev or evaluator()})
    nodes = [node("t", "trigger.manual"), write, *(extra or []), node("out", "output")]
    return graph(nodes, ("t", "write"), ("write", "out"))


def context(**judge: Any) -> ValidationContext:  # noqa: ANN401
    return ValidationContext(
        agent_versions=(
            AgentVersionInfo(id=AGENT, agent_id="a-writer"),
            AgentVersionInfo(id=JUDGE, agent_id="a-judge", **judge),
        )
    )


def issues(definition: dict[str, Any], ctx: ValidationContext | None = None) -> dict[str, Severity]:
    report = validate(definition, ctx or context())
    return {i.code.value: i.severity for i in report.issues}


def test_a_valid_evaluator_setting_raises_no_issue() -> None:
    report = validate(workflow(), context())
    assert report.valid and not report.issues, report.issues


def test_max_attempts_defaults_to_two_accepts_three_and_rejects_four_and_zero() -> None:
    assert issues(workflow(evaluator(max_attempts=3))) == {}
    assert issues(workflow(evaluator(max_attempts=2))) == {}
    assert IssueCode.INVALID_NODE_CONFIG.value in issues(workflow(evaluator(max_attempts=4)))
    assert IssueCode.INVALID_NODE_CONFIG.value in issues(workflow(evaluator(max_attempts=0)))
    parsed = WorkflowGraph.model_validate(workflow())
    assert parsed.nodes[1].config.evaluator.max_attempts == 2  # type: ignore[union-attr]
    assert parsed.nodes[1].config.evaluator.on_exhausted == "fail"  # type: ignore[union-attr]


def test_unknown_evaluator_fields_and_a_bad_on_exhausted_are_rejected() -> None:
    assert "INVALID_NODE_CONFIG" in issues(workflow(evaluator(retries=5)))
    assert "INVALID_NODE_CONFIG" in issues(workflow(evaluator(on_exhausted="ignore")))


@pytest.mark.parametrize("rubric", ["", "   \n\t", "x" * 4097, "é" * 2049])
def test_an_empty_whitespace_or_oversized_rubric_is_rejected(rubric: str) -> None:
    assert issues(workflow(evaluator(rubric=rubric)))["RUBRIC_INVALID"] is Severity.ERROR


@pytest.mark.parametrize("rubric", ["x", "x" * 4096, "é" * 2048])
def test_a_rubric_from_one_byte_to_four_kib_is_accepted(rubric: str) -> None:
    assert issues(workflow(evaluator(rubric=rubric))) == {}


def test_a_rubric_reference_is_not_allowed() -> None:
    found = issues(workflow(evaluator(rubric="Judge {{ nodes.t.output.payload }}")))
    assert found["RUBRIC_INVALID"] is Severity.ERROR


def test_an_edge_back_to_an_earlier_node_is_still_rejected_and_the_evaluator_adds_no_edge() -> None:
    definition = workflow()
    assert len(definition["edges"]) == 2  # trigger -> agent -> output: nothing for the Evaluator
    definition["edges"].append(
        {"id": "back", "source": "write", "target": "t", "source_handle": None}
    )
    assert "UNSUPPORTED_CYCLE" in issues(definition)


def test_an_unknown_archived_or_foreign_evaluator_version_is_not_found() -> None:
    only_agent = ValidationContext(agent_versions=(AgentVersionInfo(id=AGENT, agent_id="a"),))
    assert issues(workflow(), only_agent)["EVALUATOR_NOT_FOUND"] is Severity.ERROR  # other org too
    assert issues(workflow(), context(archived=True))["EVALUATOR_NOT_FOUND"] is Severity.ERROR


def test_an_evaluator_that_delegates_or_has_an_evaluator_of_its_own_is_nested() -> None:
    assert issues(workflow(), context(delegation_depth=1))["EVALUATOR_NESTED"] is Severity.ERROR
    assert issues(workflow(), context(delegates=("x",)))["EVALUATOR_NESTED"] is Severity.ERROR
    judge_node = node(
        "judge",
        "agent.run",
        {"agent_version_id": JUDGE, "evaluator": evaluator(agent_version_id=AGENT)},
    )
    both = workflow(extra=[judge_node])
    both["edges"].append({"id": "e9", "source": "write", "target": "judge", "source_handle": None})
    assert issues(both)["EVALUATOR_NESTED"] is Severity.ERROR


def test_an_evaluator_with_a_sensitive_tool_is_rejected_at_save() -> None:
    found = issues(workflow(), context(sensitive_tools=("mail.send",)))
    assert found["EVALUATOR_SENSITIVE_TOOL"] is Severity.ERROR


def test_the_same_agent_version_is_an_error_and_another_version_of_the_same_agent_a_warning() -> (
    None
):
    same = workflow(evaluator(agent_version_id=AGENT))
    assert issues(same)["EVALUATOR_SAME_AGENT"] is Severity.ERROR
    sibling = ValidationContext(
        agent_versions=(
            AgentVersionInfo(id=AGENT, agent_id="same"),
            AgentVersionInfo(id=JUDGE, agent_id="same"),
        )
    )
    assert issues(workflow(), sibling)["EVALUATOR_SAME_AGENT"] is Severity.WARNING


def test_an_evaluator_model_without_structured_output_is_rejected() -> None:
    found = issues(workflow(), context(structured_output=False))
    assert found["EVALUATOR_NO_STRUCTURED_OUTPUT"] is Severity.ERROR


def test_a_token_budget_too_small_for_two_calls_is_a_warning() -> None:
    ctx = ValidationContext(
        agent_versions=(
            AgentVersionInfo(id=AGENT, agent_id="a", max_tokens=500),
            AgentVersionInfo(id=JUDGE, agent_id="b"),
        )
    )
    assert issues(workflow(), ctx)["EVALUATOR_BUDGET_TIGHT"] is Severity.WARNING
