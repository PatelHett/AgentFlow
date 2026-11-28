"""The deterministic checks every model-written node configuration passes (ADR-009, ADR-034).

Shared by the chat builder (``assemble``) and field fill (``field_fill``). The allow-lists are
built by the caller from trusted data (the tool registry, the organization's grants and its
published Agent Versions); nothing the model, the history or the canvas says can widen them.
Error messages are written here and never repeat model output.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from workflow_generator.errors import InvalidModelOutputError
from workflow_generator.registry import NODE_SPECS
from workflow_generator.schemas import PublishedAgent
from workflow_validation import ToolInfo, ValidationContext, tool_argument_errors

# Credentials and model choice are authorization decisions made by people, never by the model.
FORBIDDEN_CONFIG_FIELDS = ("connection_id", "model")
CONNECTION_WARNING = "select a connection"


@dataclass(frozen=True)
class Allowances:
    """What a model-written config may name: granted tools and published Agent Versions."""

    tools: Mapping[str, ToolInfo] = field(default_factory=dict)
    agent_version_ids: frozenset[str] = frozenset()

    @classmethod
    def build(cls, context: ValidationContext, agents: Sequence[PublishedAgent]) -> "Allowances":
        return cls(
            tools={t.name: t for t in context.tools if t.granted},
            agent_version_ids=frozenset(a.version_id for a in agents),
        )

    def granted_tools(self) -> list[ToolInfo]:
        return [self.tools[name] for name in sorted(self.tools)]


def check_config(node_type: str, raw: Mapping[str, Any], allow: Allowances) -> dict[str, Any]:
    """The canonical config of ``node_type``, or ``InvalidModelOutputError``."""
    spec = NODE_SPECS.get(node_type)
    if spec is None:
        raise InvalidModelOutputError("the node type is not available to the assistant")
    try:
        parsed = spec.config_model.model_validate(raw)
    except ValidationError as exc:
        raise InvalidModelOutputError(f"the settings do not match {node_type}") from exc
    config: dict[str, Any] = parsed.model_dump(mode="json")
    for name in FORBIDDEN_CONFIG_FIELDS:
        if config.get(name) is not None:
            raise InvalidModelOutputError(
                f"it sets {name!r}; credentials and models are chosen by people"
            )
    if node_type == "action.tool":
        tool = allow.tools.get(config["tool"])
        if tool is None:
            raise InvalidModelOutputError("it uses a tool that is not enabled for the organization")
        if tool_argument_errors(tool, config["arguments"]):
            raise InvalidModelOutputError(
                f"its arguments do not match the input schema of {tool.name}"
            )
    if node_type == "agent.run":
        if config["agent_version_id"] not in allow.agent_version_ids:
            raise InvalidModelOutputError("it names an Agent Version that is not published here")
        if config.get("evaluator") is not None:
            raise InvalidModelOutputError("an evaluator is chosen by people, not suggested")
    return config


def needed_connection(node_type: str, config: Mapping[str, Any], allow: Allowances) -> str | None:
    """The tool name when this tool node needs a connection the person still has to select."""
    if node_type != "action.tool" or config.get("connection_id"):
        return None
    tool = allow.tools.get(str(config.get("tool")))
    return tool.name if tool is not None and tool.connection_providers else None
