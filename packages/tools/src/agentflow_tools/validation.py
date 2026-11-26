"""Bridge from the tool registry to the workflow validator's view of tools (ADR-007)."""

from collections.abc import Iterable

from agentflow_tools.registry import ToolRegistry
from workflow_validation import ToolInfo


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
