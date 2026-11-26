"""The shared Bundle checks (ADR-030 import pipeline steps 4 to 7), reused by Template cloning
(ADR-029). Pure with respect to the outside world: it reads the registry and the organization's
Grants and Connections, writes nothing and executes nothing.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from agentflow_tools import ToolRegistry
from agentflow_tools.agent_config import MAX_TOOLS_PER_AGENT, AgentSettings
from app.schemas.bundles import Bundle, BundleIssue, UnboundConnection
from app.services.bundle_format import (
    BundleError,
    check_integrity,
    check_limits,
    check_version,
    derive_tools,
    nodes_of,
    parse_strict,
    strip_connection_ids,
)
from app.services.tools import ToolService
from workflow_schema import IssueCode, Severity, ValidationReport, WorkflowGraph
from workflow_validation import AgentVersionInfo, validate

# Expected right after an import or a clone: Connections are unbound and Tools may not be Granted.
# They are reported as to-do items, not as reasons to refuse.
PENDING_CODES = frozenset({IssueCode.MISSING_CREDENTIALS, IssueCode.MISSING_PERMISSION})


@dataclass
class CheckedBundle:
    bundle: Bundle
    raw: dict[str, Any]
    hash: str
    definition: dict[str, Any]  # connection ids nulled, still with ``agent_key`` placeholders
    warnings: list[BundleIssue] = field(default_factory=list)
    unbound: list[UnboundConnection] = field(default_factory=list)
    tools_not_granted: list[str] = field(default_factory=list)
    required_tools: list[str] = field(default_factory=list)


def _paths(error: ValidationError, prefix: str = "") -> list[str]:
    paths = []
    for item in error.errors()[:10]:
        loc = ".".join(str(part) for part in item["loc"])
        paths.append(f"{prefix}{'.' if prefix and loc else ''}{loc}"[:200])
    return paths


def _schema_invalid(paths: list[str]) -> BundleError:
    return BundleError(
        422,
        "bundle_schema_invalid",
        "the file does not match the Bundle schema",
        extra={"paths": paths},
    )


def _issue(code: str, message: str, resolution: str, **where: str) -> BundleIssue:
    return BundleIssue(
        code=code, severity="error", message=message, suggested_resolution=resolution, **where
    )


def rewrite_agent_keys(definition: Mapping[str, Any], ids: Mapping[str, str]) -> dict[str, Any]:
    """A copy whose ``agent.run`` Nodes name ``agent_version_id`` instead of ``agent_key``."""
    result, _ = strip_connection_ids(definition)  # a deep copy
    for node in nodes_of(result):
        config = node.get("config")
        if node.get("type") == "agent.run" and isinstance(config, dict) and "agent_key" in config:
            config["agent_version_id"] = ids[config.pop("agent_key")]
    return result


class BundleChecker:
    def __init__(self, tools: ToolService, registry: ToolRegistry) -> None:
        self._tools = tools
        self._registry = registry

    def check(self, raw: bytes | dict[str, Any]) -> CheckedBundle:
        parsed = parse_strict(raw) if isinstance(raw, bytes) else raw  # steps 2 and 3
        check_version(parsed)  # step 4
        try:
            bundle = Bundle.model_validate(parsed)
        except ValidationError as exc:
            raise _schema_invalid(_paths(exc)) from None
        check_limits(parsed)  # step 5
        check_integrity(parsed)  # step 6
        return self._semantic(bundle, parsed)  # step 7

    # -- step 7 ----------------------------------------------------------------------------

    def _semantic(self, bundle: Bundle, parsed: dict[str, Any]) -> CheckedBundle:
        issues = self._agent_issues(bundle)
        declared, derived = sorted(set(bundle.tools)), derive_tools(parsed)
        if declared != derived or len(bundle.tools) != len(declared):
            issues.append(
                _issue(
                    "BUNDLE_TOOLS_MISMATCH",
                    "The declared Tool list does not match the Tools the Bundle uses.",
                    "Export the Workflow again; the list is derived, never trusted.",
                )
            )
        definition, removed = strip_connection_ids(bundle.workflow.definition)
        keys = {a.key for a in bundle.agents}
        placeholders = {key: str(uuid.uuid4()) for key in keys}
        for node in nodes_of(definition):
            config = node.get("config")
            if node.get("type") != "agent.run" or not isinstance(config, dict):
                continue
            if "agent_version_id" in config:  # an organization-scoped id: never accepted
                raise _schema_invalid([f"workflow.definition.nodes.{node.get('id')}.config"])
            key = config.get("agent_key")
            if key not in keys:
                issues.append(
                    _issue(
                        "UNKNOWN_AGENT_KEY",
                        f"Node {node.get('id')!r} names an Agent key that the Bundle does not "
                        "define.",
                        "Add the Agent to the Bundle or fix the key.",
                        node_id=str(node.get("id")),
                    )
                )
        if issues:
            raise self._failed(issues)
        graph_input = rewrite_agent_keys(definition, placeholders)
        try:
            WorkflowGraph.model_validate(graph_input)
        except ValidationError as exc:
            raise _schema_invalid(_paths(exc, "workflow.definition")) from None
        context = self._tools.validation_context()
        context = context.model_copy(
            update={"agent_versions": tuple(AgentVersionInfo(id=p) for p in placeholders.values())}
        )
        report = validate(graph_input, context)
        blocking = [
            i for i in report.issues if i.severity is Severity.ERROR and i.code not in PENDING_CODES
        ]
        if blocking:
            raise self._failed(self._from_report(report, only=blocking))
        warnings = [_bundle_issue(i) for i in report.issues if i.severity is Severity.WARNING]
        for node_id in removed:
            warnings.append(
                BundleIssue(
                    code="CONNECTION_REFERENCE_REMOVED",
                    severity="warning",
                    message=f"Node {node_id!r} named a Connection; it was removed.",
                    node_id=node_id,
                    suggested_resolution="Bind one of your own Connections to the Node.",
                )
            )
        return CheckedBundle(
            bundle=bundle,
            raw=parsed,
            hash=parsed["integrity"]["hash"],
            definition=definition,
            warnings=warnings,
            unbound=self.unbound(definition, report, removed),
            tools_not_granted=self.not_granted(derived),
            required_tools=derived,
        )

    def _agent_issues(self, bundle: Bundle) -> list[BundleIssue]:
        issues: list[BundleIssue] = []
        known = set(self._registry.names())
        seen: set[str] = set()
        for agent in bundle.agents:
            if agent.key in seen:
                issues.append(
                    _issue(
                        "DUPLICATE_AGENT_KEY",
                        "An Agent key is used twice.",
                        "Give every Agent its own key.",
                        agent_key=agent.key,
                    )
                )
            seen.add(agent.key)
            unknown = sorted({t for t in agent.config.tools if t not in known})
            for tool in unknown:
                issues.append(
                    _issue(
                        "UNKNOWN_TOOL",
                        f"Agent {agent.key!r} lists the unregistered Tool {tool!r}.",
                        "Use a registered Tool.",
                        agent_key=agent.key,
                    )
                )
            if len(agent.config.tools) > MAX_TOOLS_PER_AGENT:
                issues.append(
                    _issue(
                        "INVALID_AGENT_CONFIG",
                        f"Agent {agent.key!r} lists too many Tools.",
                        "An Agent holds at most 20 Tools.",
                        agent_key=agent.key,
                    )
                )
            try:
                agent_settings(agent)
            except ValidationError:
                issues.append(
                    _issue(
                        "INVALID_AGENT_CONFIG",
                        f"Agent {agent.key!r} does not satisfy the Agent Draft rules.",
                        "Check the prompt size, limits and model fields.",
                        agent_key=agent.key,
                    )
                )
        return issues

    @staticmethod
    def _failed(issues: list[BundleIssue]) -> BundleError:
        return BundleError(
            422, "bundle_validation_failed", "the Bundle did not pass validation", issues=issues
        )

    @staticmethod
    def _from_report(report: ValidationReport, only: list[Any] | None = None) -> list[BundleIssue]:
        return [_bundle_issue(i) for i in (only if only is not None else report.issues)]

    def unbound(
        self, definition: dict[str, Any], report: ValidationReport, removed: list[str]
    ) -> list[UnboundConnection]:
        wanted = {i.node_id for i in report.issues if i.code is IssueCode.MISSING_CREDENTIALS}
        wanted |= set(removed)
        found = []
        for node in nodes_of(definition):
            if node.get("id") in wanted:
                config = node.get("config", {})
                found.append(
                    UnboundConnection(
                        node_id=str(node["id"]),
                        label=str(node.get("metadata", {}).get("label", node["id"])),
                        needs=str(config.get("tool") or node.get("type")),
                    )
                )
        return sorted(found, key=lambda c: c.node_id)

    def not_granted(self, tools: list[str]) -> list[str]:
        """Registered Tools of ``tools`` that the organization has not been Granted."""
        registered = set(self._registry.names())
        granted = {t.name for t in self._tools.validation_context().tools if t.granted}
        return [t for t in tools if t in registered and t not in granted]


def agent_settings(agent: Any) -> AgentSettings:  # noqa: ANN401 - a BundleAgent
    """The ADR-020 Draft for a Bundle Agent. ``private_egress_override`` is never taken from a
    Bundle: only an Owner or Admin may set it, on the Draft (ADR-031)."""
    return AgentSettings.model_validate(
        {
            "name": agent.name,
            "description": agent.description,
            "system_prompt": agent.config.system_prompt,
            "provider": agent.config.provider,
            "model": agent.config.model,
            "temperature": agent.config.temperature,
            "allowed_tools": list(agent.config.tools),
            "limits": agent.config.limits.model_dump(),
            "execution_mode": agent.config.execution_mode,
            "private_egress_override": False,
        }
    )


def _bundle_issue(issue: Any) -> BundleIssue:  # noqa: ANN401 - a ValidationIssue
    return BundleIssue(
        code=issue.code.value,
        severity=issue.severity.value,
        message=issue.message,
        node_id=issue.node_id,
        suggested_resolution=issue.suggested_resolution,
    )
