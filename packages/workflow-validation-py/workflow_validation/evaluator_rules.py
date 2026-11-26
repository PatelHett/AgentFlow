"""ADR-027 rules for the `evaluator` setting of an `agent.run` node.

The Evaluator is part of the Node, not an edge: nothing here touches the graph, so the cycle rule
is unchanged. The facts about the Evaluator Agent Version come from the caller through
``ValidationContext.agent_versions`` (the engine never looks anything up).
"""

from collections.abc import Mapping
from typing import Any

from workflow_schema.validation_report import IssueCode, Severity, ValidationIssue
from workflow_validation.context import AgentVersionInfo, ValidationContext
from workflow_validation.rules import _issue, _nodes, _str_id

MAX_RUBRIC_BYTES = 4096
MIN_TOKENS_FOR_TWO_CALLS = 2000  # a budget below this cannot cover an attempt and its Evaluator


def evaluator_version_ids(definition: Mapping[str, Any]) -> list[str]:
    """The Evaluator Agent Version ids named by the `agent.run` nodes of a definition."""
    found: list[str] = []
    for _, config in _agent_nodes(definition):
        evaluator = config.get("evaluator")
        if isinstance(evaluator, Mapping):
            version_id = evaluator.get("agent_version_id")
            if isinstance(version_id, str) and version_id not in found:
                found.append(version_id)
    return found


def _agent_nodes(
    definition: Mapping[str, Any],
) -> list[tuple[Mapping[str, Any], Mapping[str, Any]]]:
    return [
        (n, n["config"])
        for n in _nodes(definition)
        if n.get("type") == "agent.run" and isinstance(n.get("config"), Mapping)
    ]


def _rubric_problem(rubric: object) -> str | None:
    if not isinstance(rubric, str) or not rubric.strip():
        return "The rubric is empty."
    if len(rubric.encode()) > MAX_RUBRIC_BYTES:
        return f"The rubric is larger than {MAX_RUBRIC_BYTES} bytes."
    if "{{" in rubric:
        return "The rubric cannot contain References: it is trusted text."
    return None


def check_evaluators(
    definition: Mapping[str, Any], context: ValidationContext
) -> list[ValidationIssue]:
    known: dict[str, AgentVersionInfo] | None = (
        None if context.agent_versions is None else {v.id: v for v in context.agent_versions}
    )
    nodes = _agent_nodes(definition)
    # versions that run as the Agent of a node which has an Evaluator of its own
    with_evaluator = {
        str(config.get("agent_version_id"))
        for _, config in nodes
        if isinstance(config.get("evaluator"), Mapping)
    }
    issues: list[ValidationIssue] = []
    for node, config in nodes:
        evaluator = config.get("evaluator")
        if not isinstance(evaluator, Mapping):
            continue
        node_id = _str_id(node)

        def problem(
            code: IssueCode, severity: Severity, message: str, fix: str, _node: str | None = node_id
        ) -> None:
            issues.append(_issue(code, severity, message, fix, node_id=_node))

        if "rubric" in evaluator and (error := _rubric_problem(evaluator["rubric"])):
            problem(
                IssueCode.RUBRIC_INVALID,
                Severity.ERROR,
                f"Node {node_id!r}: {error}",
                "Write a rubric of 1 byte to 4 KiB of plain text without References.",
            )
        version_id = evaluator.get("agent_version_id")
        agent_id = config.get("agent_version_id")
        if not isinstance(version_id, str) or known is None:
            continue  # shape errors are reported by the config rule; no lookups available
        judge = known.get(version_id)
        if judge is None or judge.archived or not judge.visible:
            problem(
                IssueCode.EVALUATOR_NOT_FOUND,
                Severity.ERROR,
                f"Node {node_id!r} names Evaluator Agent Version {version_id!r}, which is not "
                "available in this organization.",
                "Select a published, non-archived Agent Version of this organization.",
            )
            continue
        if version_id == agent_id:
            problem(
                IssueCode.EVALUATOR_SAME_AGENT,
                Severity.ERROR,
                f"Node {node_id!r} uses the same Agent Version as its own Evaluator.",
                "Select a different Agent Version as the Evaluator.",
            )
        elif isinstance(agent_id, str) and (agent := known.get(agent_id)) is not None:
            if judge.agent_id is not None and judge.agent_id == agent.agent_id:
                problem(
                    IssueCode.EVALUATOR_SAME_AGENT,
                    Severity.WARNING,
                    f"Node {node_id!r}: the Evaluator is another version of the same Agent; a "
                    "model checking itself is a weak check.",
                    "Prefer a separate Agent as the Evaluator.",
                )
            if agent.max_tokens is not None and agent.max_tokens < MIN_TOKENS_FOR_TWO_CALLS:
                problem(
                    IssueCode.EVALUATOR_BUDGET_TIGHT,
                    Severity.WARNING,
                    f"Node {node_id!r}: the Agent's token budget may not cover an attempt and "
                    "an Evaluator call.",
                    f"Raise the Agent's token budget to at least {MIN_TOKENS_FOR_TWO_CALLS}.",
                )
        if judge.delegation_depth != 0 or judge.delegates or version_id in with_evaluator:
            problem(
                IssueCode.EVALUATOR_NESTED,
                Severity.ERROR,
                f"Node {node_id!r}: the Evaluator may not delegate or have an Evaluator of its "
                "own.",
                "Use an Agent Version with delegation depth 0, no delegates and no Evaluator.",
            )
        if judge.sensitive_tools:
            problem(
                IssueCode.EVALUATOR_SENSITIVE_TOOL,
                Severity.ERROR,
                f"Node {node_id!r}: the Evaluator has Sensitive Tools "
                f"({', '.join(judge.sensitive_tools)}).",
                "Remove the Sensitive Tools from the Evaluator Agent.",
            )
        if not judge.structured_output:
            problem(
                IssueCode.EVALUATOR_NO_STRUCTURED_OUTPUT,
                Severity.ERROR,
                f"Node {node_id!r}: the Evaluator's model does not support structured output.",
                "Select a model with structured output for the Evaluator.",
            )
    return issues
