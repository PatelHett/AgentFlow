"""Agent configuration (ADR-020): the one definition the API (save, publish, Playground) and the
worker (``agent.run`` executor) share.

* ``AgentSettings`` is the Draft / Agent Version configuration with the save-time limits.
* ``is_sensitive`` is the product term "Sensitive Tool" over the trusted ``ToolSpec`` flags.
* ``effective_tools`` is the Agent's tool list intersected with the organization's Grants.
* ``ProviderResolver`` is the seam ADR-023 (organization LLM settings) plugs into.
* ``separation_check`` is the hook ADR-031 (untrusted content) plugs into at publish time.

Nothing here reads a prompt: permissions come from tool registration and Grants only.
"""

from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from agentflow_llm import LLMProvider
from agentflow_tools.errors import UnknownToolError
from agentflow_tools.registry import ToolRegistry
from agentflow_tools.spec import ToolSpec

MAX_SYSTEM_PROMPT_BYTES = 32 * 1024
MAX_TOOLS_PER_AGENT = 20
MAX_AGENTS_PER_ORGANIZATION = 200
MAX_TOOL_CALLS = 25
MAX_RETRIES = 5
MAX_TIMEOUT_SECONDS = 600
MAX_DELEGATION_DEPTH = 2

ExecutionMode = Literal["approval", "autonomous"]


class AgentLimits(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_tool_calls: int = Field(default=5, ge=0, le=MAX_TOOL_CALLS)
    max_retries: int = Field(default=2, ge=0, le=MAX_RETRIES)  # malformed output, transient errors
    timeout_seconds: int = Field(default=120, ge=1, le=MAX_TIMEOUT_SECONDS)  # whole run
    delegation_depth: int = Field(default=1, ge=0, le=MAX_DELEGATION_DEPTH)  # ADR-025


class AgentSettings(BaseModel):
    """Everything an Agent holds; the Draft and every Agent Version store exactly this."""

    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    description: Annotated[str, StringConstraints(max_length=2000)] = ""
    system_prompt: Annotated[str, StringConstraints(min_length=1)]
    provider: Annotated[str, StringConstraints(min_length=1, max_length=50)] = "openai"
    model: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    allowed_tools: list[str] = Field(default_factory=list, max_length=MAX_TOOLS_PER_AGENT)
    limits: AgentLimits = Field(default_factory=AgentLimits)
    execution_mode: ExecutionMode = "approval"

    @field_validator("system_prompt")
    @classmethod
    def _prompt_size(cls, value: str) -> str:
        if len(value.encode()) > MAX_SYSTEM_PROMPT_BYTES:
            raise ValueError("system prompt is larger than 32 KiB")
        return value


def is_sensitive(spec: ToolSpec) -> bool:
    """A Sensitive Tool sends, writes or deletes: the trusted registration says so (the
    ``requires_approval`` flag, or a per-input predicate such as ``http.request``'s)."""
    return spec.requires_approval or spec.approval_predicate is not None


def sensitive_tools(registry: ToolRegistry, names: Iterable[str]) -> list[str]:
    """The names (in the given order) that are registered and sensitive."""
    found: list[str] = []
    for name in names:
        try:
            if is_sensitive(registry.get(name)):
                found.append(name)
        except UnknownToolError:
            continue
    return found


def effective_tools(
    allowed: Collection[str], granted: Collection[str], authorized: Collection[str] | None = None
) -> list[str]:
    """Agent tool list ∩ organization Grants (∩ the execution's authorization when given),
    keeping the Agent's order."""
    return [
        t
        for t in dict.fromkeys(allowed)
        if t in granted and (authorized is None or t in authorized)
    ]


@dataclass(frozen=True)
class ResolvedModel:
    """What a run actually uses: recorded on the Step for reproducibility."""

    provider: str  # the provider as resolved (ADR-023 may map an alias to a concrete provider)
    model: str  # the model name as resolved
    tool_calling: bool
    structured_output: bool
    llm: LLMProvider | None  # None when only validating (publish time)


class ProviderResolver(Protocol):
    """ADR-023 integration point: ``resolve`` maps an Agent's provider/model (and the organization's
    LLM settings, once they exist) to a usable provider. Raise ``ProviderUnavailableError`` when
    the provider or model does not exist for the organization."""

    def resolve(self, organization_id: object, provider: str, model: str) -> ResolvedModel: ...


class ProviderUnavailableError(Exception):
    """The provider or model does not exist (or is not enabled) for the organization."""


class FactoryProviderResolver:
    """Today's resolver: the one provider factory the process already has (OpenAI in production,
    the mock in tests). Only the provider names in ``providers`` exist; every model is accepted
    and assumed to support tool calling and structured output (what the runtime needs)."""

    def __init__(
        self, factory: Callable[[], LLMProvider] | None, providers: Collection[str] = ("openai",)
    ) -> None:
        self._factory = factory
        self._providers = frozenset(providers)

    def resolve(self, organization_id: object, provider: str, model: str) -> ResolvedModel:
        if provider not in self._providers or not model:
            raise ProviderUnavailableError(f"unknown provider or model: {provider}/{model}")
        llm = self._factory() if self._factory is not None else None
        return ResolvedModel(provider, model, True, True, llm)


class SeparationCheck(Protocol):
    """ADR-031 integration point: the private-data / egress separation check. Returns the
    problems (empty: allowed) for the effective tools of an Agent being published."""

    def __call__(self, registry: ToolRegistry, tools: Collection[str]) -> list[str]: ...


def permissive_separation_check(registry: ToolRegistry, tools: Collection[str]) -> list[str]:
    """Placeholder until ADR-031 lands: nothing is rejected."""
    return []
