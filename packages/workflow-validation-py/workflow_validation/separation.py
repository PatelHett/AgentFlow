"""ADR-031 separation rule: Private Data must not reach an Egress Tool.

Two checks over the raw definition, both pure:

* ``AGENT_PRIVATE_AND_EGRESS_TOOLS``: one ``agent.llm`` node whose ``allowed_tools`` holds both a
  private-data tool and an egress tool, unless the node sets ``private_egress_override`` (the
  Owner/Admin override; with it the runtime forces an Approval on every egress call).
* ``PRIVATE_DATA_REACHES_EGRESS``: Private Data flowing along edges into an egress sink (an
  ``action.tool`` node with an egress tool, an ``action.http`` node, or an ``agent.llm`` node that
  holds an egress tool) with no ``approval.human`` node on the path. The label is carried by every
  node that runs a private-data tool or an agent holding one, and propagates to everything
  downstream: conservative on purpose (a model's output derived from private data is private).

Data flow is taken from edges, because the node catalogue (ADR-019) is still being defined; the
check cannot see what one agent composes at run time or text typed in as a literal. That gap is
why one agent may not hold both kinds of tool.
"""

from collections import deque
from collections.abc import Mapping
from typing import Any

from workflow_schema.validation_report import IssueCode, Severity, ValidationIssue
from workflow_validation.context import ToolInfo, ValidationContext
from workflow_validation.rules import _edges, _issue, _nodes, _str_id

APPROVAL_NODE = "approval.human"


def _held_tools(node: Mapping[str, Any], tools: Mapping[str, ToolInfo]) -> list[ToolInfo]:
    """The tools a node can call: its single ``tool`` or an agent's ``allowed_tools``."""
    config = node.get("config")
    if not isinstance(config, Mapping):
        return []
    if node.get("type") == "action.tool":
        names = [config.get("tool")]
    elif node.get("type") == "agent.llm":
        raw = config.get("allowed_tools")
        names = list(raw) if isinstance(raw, list) else []
    else:
        return []
    return [tools[n] for n in names if isinstance(n, str) and n in tools]


def check_private_data_separation(
    definition: Mapping[str, Any], context: ValidationContext
) -> list[ValidationIssue]:
    tools = {t.name: t for t in context.tools}
    issues: list[ValidationIssue] = []
    nodes: dict[str, Mapping[str, Any]] = {}
    for node in _nodes(definition):
        node_id = _str_id(node)
        if node_id is not None:
            nodes[node_id] = node

    private_sources: list[str] = []
    egress_sinks: set[str] = set()
    for node_id, node in nodes.items():
        held = _held_tools(node, tools)
        has_private = any(t.private_data for t in held)
        has_egress = any(t.egress for t in held) or node.get("type") == "action.http"
        if has_private:
            private_sources.append(node_id)
        if has_egress:
            egress_sinks.add(node_id)
        config = node.get("config")
        overridden = isinstance(config, Mapping) and config.get("private_egress_override") is True
        if node.get("type") == "agent.llm" and has_private and has_egress and not overridden:
            issues.append(
                _issue(
                    IssueCode.AGENT_PRIVATE_AND_EGRESS_TOOLS,
                    Severity.ERROR,
                    f"Agent node {node_id!r} holds both a private-data tool and an egress tool, "
                    "so injected text in private data could send it out.",
                    "Split the work into two agents with an approval node between them, or ask "
                    "an organization owner or admin to enable the override for this agent.",
                    node_id=node_id,
                )
            )

    outgoing: dict[str, list[tuple[str, str | None]]] = {}
    for edge in _edges(definition):
        source, target = edge.get("source"), edge.get("target")
        if isinstance(source, str) and isinstance(target, str) and source in nodes:
            edge_id = edge.get("id")
            outgoing.setdefault(source, []).append(
                (target, edge_id if isinstance(edge_id, str) else None)
            )

    tainted: set[str] = set(private_sources)
    queue = deque(private_sources)
    reported: set[tuple[str, str | None]] = set()
    while queue:
        current = queue.popleft()
        for target, edge_id in outgoing.get(current, []):
            if target not in nodes:
                continue
            if nodes[target].get("type") == APPROVAL_NODE:
                continue  # an Approval node on the path clears it
            if target in egress_sinks and (target, edge_id) not in reported:
                reported.add((target, edge_id))
                issues.append(
                    _issue(
                        IssueCode.PRIVATE_DATA_REACHES_EGRESS,
                        Severity.ERROR,
                        f"Private data from node {current!r} reaches node {target!r}, which "
                        "sends data out of the platform, with no approval on the path.",
                        "Add an approval node between them, or keep private data and egress "
                        "tools in separate workflows.",
                        node_id=target,
                        edge_id=edge_id,
                    )
                )
            if target not in tainted:
                tainted.add(target)
                queue.append(target)
    return issues
