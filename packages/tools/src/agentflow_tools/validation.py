"""Bridge from the tool registry to the workflow validator's view of tools (ADR-007)."""

from collections.abc import Iterable, Mapping
from typing import Any

from agentflow_llm import ModelRegistry
from agentflow_tools.agent_config import sensitive_tools
from agentflow_tools.registry import ToolRegistry
from workflow_validation import AgentVersionInfo, ToolInfo


def agent_version_info(
    version_id: str,
    config: Mapping[str, Any],
    registry: ToolRegistry,
    *,
    agent_id: str | None = None,
    archived: bool = False,
) -> AgentVersionInfo:
    """What the ADR-027 Evaluator rules need to know about a stored Agent Version configuration.
    Sensitivity is read from the trusted registration of the version's allowed tools."""
    allowed = config.get("allowed_tools")
    limits = config.get("limits")
    limits = limits if isinstance(limits, Mapping) else {}
    delegates = config.get("delegates")
    tokens = limits.get("max_tokens")
    model = config.get("model")
    return AgentVersionInfo(
        id=version_id,
        agent_id=agent_id,
        archived=archived,
        delegation_depth=int(limits.get("delegation_depth", 1)),  # the AgentLimits default
        delegates=tuple(str(d) for d in delegates) if isinstance(delegates, list) else (),
        sensitive_tools=tuple(
            sensitive_tools(registry, [t for t in allowed if isinstance(t, str)])
            if isinstance(allowed, list)
            else ()
        ),
        structured_output=ModelRegistry().capabilities_for(
            model if isinstance(model, str) else None
        ).schema_output,
        max_tokens=tokens if isinstance(tokens, int) else None,
    )


def tool_infos(registry: ToolRegistry, granted: Iterable[str]) -> tuple[ToolInfo, ...]:
    enabled = set(granted)
    return tuple(
        ToolInfo(
            name=d.name,
            description=d.description,
            input_schema=d.input_schema,
            granted=d.name in enabled,
            connection_providers=d.connection_providers,
            private_data=d.private_data,
            egress=d.egress,
        )
        for d in registry.describe_all()
    )
