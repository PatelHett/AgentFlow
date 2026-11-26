"""The catalogue of tools. Registration happens in trusted application code at startup only."""

from agentflow_tools.errors import (
    DuplicateToolError,
    InvalidToolNameError,
    RegistryLockedError,
    UnknownToolError,
)
from agentflow_tools.spec import PROVIDERS_BY_KIND, TOOL_NAME, ToolDescriptor, ToolSpec


class ToolRegistry:
    """There is deliberately no way to register a tool from data (a name, a URL, a module path):
    callers hand in a ``ToolSpec`` holding Python code, and startup code then calls ``seal``."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}
        self._sealed = False

    def register(self, spec: ToolSpec) -> None:
        if self._sealed:
            raise RegistryLockedError("the tool registry is sealed")
        if not TOOL_NAME.match(spec.name):
            raise InvalidToolNameError(f"invalid tool name {spec.name!r}")
        if spec.name in self._tools:
            raise DuplicateToolError(f"tool {spec.name!r} is already registered")
        self._tools[spec.name] = spec

    def seal(self) -> None:
        self._sealed = True

    def get(self, name: str) -> ToolSpec:
        try:
            return self._tools[name]
        except KeyError:
            raise UnknownToolError(f"unknown tool {name!r}") from None

    def names(self) -> list[str]:
        return sorted(self._tools)

    def describe(self, name: str) -> ToolDescriptor:
        spec = self.get(name)
        return ToolDescriptor(
            name=spec.name,
            description=spec.description,
            input_schema=spec.input_model.model_json_schema(),
            output_schema=spec.output_model.model_json_schema(),
            timeout_seconds=spec.timeout_seconds,
            requires_approval=spec.requires_approval,
            idempotent=spec.idempotent,
            connection_kind=spec.connection_kind,
            connection_providers=PROVIDERS_BY_KIND.get(spec.connection_kind or "", ()),
            side_effects=spec.side_effects,
            private_data=spec.private_data,
            egress=spec.egress,
            sensitive=spec.sensitive,
        )

    def describe_all(self) -> list[ToolDescriptor]:
        return [self.describe(name) for name in self.names()]
