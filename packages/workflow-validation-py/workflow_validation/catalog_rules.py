"""ADR-019 rules for the node catalog: `output`, `agent.run` and the deprecated `agent.llm`."""

from collections.abc import Mapping
from typing import Any

from workflow_schema.validation_report import IssueCode, Severity, ValidationIssue
from workflow_validation.context import ValidationContext
from workflow_validation.rules import _edges, _issue, _nodes, _str_id


def check_output_nodes(definition: Mapping[str, Any]) -> list[ValidationIssue]:
    """At most one `output` node; it consumes data (is fed) and nothing follows it."""
    outputs = [n for n in _nodes(definition) if n.get("type") == "output"]
    issues: list[ValidationIssue] = []
    if len(outputs) > 1:
        ids = sorted(str(_str_id(n)) for n in outputs)
        issues.append(
            _issue(
                IssueCode.MULTIPLE_OUTPUT_NODES,
                Severity.ERROR,
                f"A workflow may have at most one output node, found {len(outputs)}: {ids}.",
                "Keep one output node and remove the others.",
                node_id=ids[0],
            )
        )
    output_ids = {_str_id(n) for n in outputs}
    for edge in _edges(definition):
        if edge.get("source") in output_ids:
            issues.append(
                _issue(
                    IssueCode.OUTPUT_NODE_HAS_SUCCESSOR,
                    Severity.ERROR,
                    f"Output node {edge.get('source')!r} has a successor; it ends the workflow.",
                    "Remove the edge leaving the output node.",
                    node_id=str(edge.get("source")),
                    edge_id=str(edge.get("id")),
                )
            )
    fed = {edge.get("target") for edge in _edges(definition)}
    for node in outputs:
        if _str_id(node) not in fed:
            issues.append(
                _issue(
                    IssueCode.OUTPUT_UNFED,
                    Severity.ERROR,
                    f"Output node {_str_id(node)!r} has no incoming edge, so it has no result.",
                    "Connect the node whose data is the workflow result to the output node.",
                    node_id=_str_id(node),
                )
            )
    return issues


def check_deprecated_nodes(definition: Mapping[str, Any]) -> list[ValidationIssue]:
    return [
        _issue(
            IssueCode.DEPRECATED_NODE,
            Severity.WARNING,
            f"Node {_str_id(n)!r} uses the deprecated agent.llm type.",
            "Upgrade it to agent.run: create an Agent from the prompt and reference its "
            "Agent Version. Existing workflow versions keep running unchanged.",
            node_id=_str_id(n),
        )
        for n in _nodes(definition)
        if n.get("type") == "agent.llm"
    ]


def agent_version_ids(definition: Mapping[str, Any]) -> list[str]:
    """The Agent Version ids the ``agent.run`` nodes of a definition name (the caller looks them up
    and passes the ones it found as ``ValidationContext.agent_versions``)."""
    from workflow_validation.control_flow import flatten  # noqa: PLC0415 (import cycle)

    found: list[str] = []
    for node in _nodes(flatten(definition)[0]):
        config = node.get("config")
        if node.get("type") == "agent.run" and isinstance(config, Mapping):
            version_id = config.get("agent_version_id")
            if isinstance(version_id, str) and version_id not in found:
                found.append(version_id)
            evaluator = config.get("evaluator")  # ADR-027: looked up with the Agent Versions
            judge = evaluator.get("agent_version_id") if isinstance(evaluator, Mapping) else None
            if isinstance(judge, str) and judge not in found:
                found.append(judge)
    return found


def check_agent_run_nodes(
    definition: Mapping[str, Any], context: ValidationContext
) -> list[ValidationIssue]:
    """An `agent.run` node names an Agent Version of this organization (ADR-020 supplies them)."""
    if context.agent_versions is None:
        return []
    known = {v.id: v for v in context.agent_versions}
    issues: list[ValidationIssue] = []
    for node in _nodes(definition):
        config = node.get("config")
        if node.get("type") != "agent.run" or not isinstance(config, Mapping):
            continue
        version_id = config.get("agent_version_id")
        if not isinstance(version_id, str):
            continue  # reported by the node config rule
        found = known.get(version_id)
        if found is None:
            issues.append(
                _issue(
                    IssueCode.UNKNOWN_AGENT_VERSION,
                    Severity.ERROR,
                    f"Node {_str_id(node)!r} references Agent Version {version_id!r}, "
                    "which does not exist.",
                    "Publish the Agent and select one of its Agent Versions.",
                    node_id=_str_id(node),
                )
            )
        elif not found.visible:
            issues.append(
                _issue(
                    IssueCode.AGENT_VERSION_NOT_VISIBLE,
                    Severity.ERROR,
                    f"Node {_str_id(node)!r} references Agent Version {version_id!r}, "
                    "which belongs to another organization.",
                    "Select an Agent Version owned by this organization.",
                    node_id=_str_id(node),
                )
            )
    return issues
