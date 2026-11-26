"""Model capability flags (ADR-023). Trusted code, not user input.

Unknown models have no capabilities until they are registered here, so a typo or an exotic model
can never silently be treated as able to call tools.
"""

from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from agentflow_llm.errors import LLMCapabilityError


class Capability(StrEnum):
    TOOL_CALLING = "tool_calling"
    JSON_OUTPUT = "json_output"
    SCHEMA_OUTPUT = "schema_output"


class ModelCapabilities(BaseModel):
    model_config = ConfigDict(frozen=True)

    tool_calling: bool = False
    json_output: bool = False
    schema_output: bool = False
    context_window: int | None = None

    def missing(self, needs: Iterable[Capability]) -> tuple[str, ...]:
        return tuple(c.value for c in needs if not getattr(self, c.value))


NO_CAPABILITIES = ModelCapabilities()
_EVERYTHING = ModelCapabilities(
    tool_calling=True, json_output=True, schema_output=True, context_window=128_000
)
_TOOLS_AND_JSON = ModelCapabilities(tool_calling=True, json_output=True, context_window=128_000)
_JSON_ONLY = ModelCapabilities(json_output=True, context_window=64_000)

# Longest matching prefix wins. Names cover OpenAI, Ollama (``llama3.1:8b``), Groq
# (``llama-3.3-70b-versatile``) and OpenRouter (``meta-llama/llama-3.3-70b-instruct:free``).
_FAMILIES: dict[str, ModelCapabilities] = {
    "gpt-4o": _EVERYTHING,
    "gpt-4.1": _EVERYTHING,
    "openai/gpt-": _EVERYTHING,
    "openai/gpt-oss": _EVERYTHING,
    "gpt-oss": _EVERYTHING,
    "llama3.1": _EVERYTHING,
    "llama3.2": _EVERYTHING,
    "qwen2.5": _EVERYTHING,
    "llama-3": _TOOLS_AND_JSON,
    "meta-llama/llama-3": _TOOLS_AND_JSON,
    "mistral": _TOOLS_AND_JSON,
    "mistralai/": _TOOLS_AND_JSON,
    "qwen": _TOOLS_AND_JSON,
    "deepseek": _JSON_ONLY,
}


class ModelRegistry:
    def __init__(self, extra: dict[str, ModelCapabilities] | None = None) -> None:
        self._families = {**_FAMILIES, **(extra or {})}

    def register(self, model_prefix: str, capabilities: ModelCapabilities) -> None:
        self._families[model_prefix] = capabilities

    def capabilities_for(self, model: str | None) -> ModelCapabilities:
        if not model:
            return NO_CAPABILITIES
        best = max((p for p in self._families if model.startswith(p)), key=len, default=None)
        return self._families[best] if best is not None else NO_CAPABILITIES

    def require(self, model: str | None, needs: Iterable[Capability]) -> ModelCapabilities:
        capabilities = self.capabilities_for(model)
        missing = capabilities.missing(needs)
        if missing:
            raise LLMCapabilityError(
                f"Model {model!r} lacks required capability: {', '.join(missing)}",
                model=model or "",
                missing=missing,
            )
        return capabilities


DEFAULT_MODEL_REGISTRY = ModelRegistry()
