"""ADR-019 seam: the `output`, `agent.run` and `agent.llm` rules through validate()."""

from typing import Any

from workflow_schema import IssueCode, Severity
from workflow_validation import AgentVersionInfo, ValidationContext, validate


def node(node_id: str, type_: str, config: dict[str, Any] | None = None) -> dict[str, Any]:
    category = {"output": "output"}.get(type_, type_.split(".")[0])
    if type_ == "approval.human":
        category = "action"
    ports = {
        "inputs": [] if type_.startswith("trigger.") else [_payload()],
        "outputs": [] if type_ == "output" else [_payload()],
    }
    return {
        "id": node_id,
        "type": type_,
        "category": category,
        "config": config or {},
        **ports,
        "metadata": {"label": node_id, "description": None, "position": {"x": 0, "y": 0}},
        "execution": {"timeout_seconds": None, "max_attempts": 1, "retry_backoff_seconds": 0},
    }


def _payload() -> dict[str, Any]:
    return {"name": "payload", "type": "any", "required": True}


def graph(nodes: list[dict[str, Any]], *edges: tuple[str, str]) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "nodes": nodes,
        "edges": [
            {"id": f"e{i}", "source": s, "target": t, "source_handle": None}
            for i, (s, t) in enumerate(edges)
        ],
    }


def codes(definition: dict[str, Any], context: ValidationContext | None = None) -> set[str]:
    report = validate(definition, context or ValidationContext())
    return {i.code.value for i in report.issues}


def test_output_node_with_one_input_edge_is_valid() -> None:
    definition = graph([node("t", "trigger.manual"), node("out", "output")], ("t", "out"))
    report = validate(definition, ValidationContext())
    assert report.valid, report.issues


def test_two_output_nodes_are_rejected() -> None:
    definition = graph(
        [node("t", "trigger.manual"), node("o1", "output"), node("o2", "output")],
        ("t", "o1"),
        ("t", "o2"),
    )
    assert "MULTIPLE_OUTPUT_NODES" in codes(definition)


def test_output_node_cannot_have_a_successor() -> None:
    definition = graph(
        [
            node("t", "trigger.manual"),
            node("o", "output"),
            node("x", "action.transform", {"expression": "1"}),
        ],
        ("t", "o"),
        ("o", "x"),
    )
    assert "OUTPUT_NODE_HAS_SUCCESSOR" in codes(definition)


def test_output_node_without_an_incoming_edge_is_unfed() -> None:
    definition = graph([node("t", "trigger.manual"), node("o", "output")])
    assert "OUTPUT_UNFED" in codes(definition)


def test_agent_llm_is_deprecated_but_still_valid() -> None:
    definition = graph(
        [node("t", "trigger.manual"), node("a", "agent.llm", {"prompt": "Summarize"})],
        ("t", "a"),
    )
    report = validate(definition, ValidationContext())
    assert report.valid
    deprecated = [i for i in report.issues if i.code is IssueCode.DEPRECATED_NODE]
    assert [(i.node_id, i.severity) for i in deprecated] == [("a", Severity.WARNING)]
    assert "agent.run" in deprecated[0].suggested_resolution


def _agent_run(version: str = "av-1", inputs: dict[str, Any] | None = None) -> dict[str, Any]:
    return node("a", "agent.run", {"agent_version_id": version, "inputs": inputs or {}})


def test_agent_run_is_valid_without_agent_version_lookup() -> None:
    definition = graph([node("t", "trigger.manual"), _agent_run()], ("t", "a"))
    assert validate(definition, ValidationContext()).valid


def test_agent_run_with_an_unknown_agent_version_is_rejected() -> None:
    definition = graph([node("t", "trigger.manual"), _agent_run("nope")], ("t", "a"))
    context = ValidationContext(agent_versions=(AgentVersionInfo(id="av-1"),))
    assert "UNKNOWN_AGENT_VERSION" in codes(definition, context)


def test_agent_run_with_another_organizations_version_is_not_visible() -> None:
    definition = graph([node("t", "trigger.manual"), _agent_run("av-x")], ("t", "a"))
    context = ValidationContext(agent_versions=(AgentVersionInfo(id="av-x", visible=False),))
    found = codes(definition, context)
    assert "AGENT_VERSION_NOT_VISIBLE" in found
    assert "UNKNOWN_AGENT_VERSION" not in found


def test_agent_run_with_a_visible_version_is_valid() -> None:
    definition = graph([node("t", "trigger.manual"), _agent_run("av-1")], ("t", "a"))
    context = ValidationContext(agent_versions=(AgentVersionInfo(id="av-1"),))
    assert validate(definition, context).valid


def test_cycles_are_still_rejected_with_the_new_nodes_present() -> None:
    definition = graph(
        [
            node("t", "trigger.manual"),
            node("a", "action.transform", {"expression": "1"}),
            node("b", "action.transform", {"expression": "1"}),
            node("o", "output"),
        ],
        ("t", "a"),
        ("a", "b"),
        ("b", "a"),
        ("b", "o"),
    )
    assert "UNSUPPORTED_CYCLE" in codes(definition)
