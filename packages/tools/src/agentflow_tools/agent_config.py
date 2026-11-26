"""Agent configuration (ADR-020): the one definition the API (save, publish, Playground) and the
worker (``agent.run`` executor) share.

* ``AgentSettings`` is the Draft / Agent Version configuration with the save-time limits.
* ``is_sensitive`` is the product term "Sensitive Tool" over the trusted ``ToolSpec`` flags.
* ``effective_tools`` is the Agent's tool list intersected with the organization's Grants.
* The model provider is resolved by ADR-023's ``LLMProviderResolver`` (a ``RequestedProvider`` from
  the Agent's provider and model) and the private-data / egress rule is ADR-031's
  ``check_agent_tool_separation``; the API and the worker call them, nothing is defined here.

Nothing here reads a prompt: permissions come from tool registration and Grants only.
"""

import uuid
from collections.abc import Collection, Iterable
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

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
MAX_DELEGATES_PER_AGENT = 10  # ADR-025
DEFAULT_TOKEN_BUDGET = 50_000  # ADR-025: tokens per root Step, delegates included
MAX_TOKEN_BUDGET = 1_000_000
MAX_STEP_TOKENS = 5_000_000

ExecutionMode = Literal["approval", "autonomous"]


class AgentLimits(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_tool_calls: int = Field(default=5, ge=0, le=MAX_TOOL_CALLS)
    max_retries: int = Field(default=2, ge=0, le=MAX_RETRIES)  # malformed output, transient errors
    timeout_seconds: int = Field(default=120, ge=1, le=MAX_TIMEOUT_SECONDS)  # whole run
    delegation_depth: int = Field(default=1, ge=0, le=MAX_DELEGATION_DEPTH)  # ADR-025
    token_budget: int = Field(default=DEFAULT_TOKEN_BUDGET, ge=1, le=MAX_TOKEN_BUDGET)  # ADR-025
    # ADR-027: the Step's token pool (prompt + completion of every attempt and Evaluator call);
    # None keeps the Step bounded only by the tool-call cap, the timeout and the attempt ceiling
    max_tokens: int | None = Field(default=None, ge=1, le=MAX_STEP_TOKENS)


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
    # ADR-031: an Owner or Admin lets this Agent hold a private-data and an egress Tool together;
    # every egress call then needs an Approval (the gateway's ``force_egress_approval``).
    private_egress_override: bool = False
    # ADR-025: Agent Version ids this Agent may call as Tools ``agent.<name>`` (pinned versions)
    delegates: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_DELEGATES_PER_AGENT)

    @field_validator("system_prompt")
    @classmethod
    def _prompt_size(cls, value: str) -> str:
        if len(value.encode()) > MAX_SYSTEM_PROMPT_BYTES:
            raise ValueError("system prompt is larger than 32 KiB")
        return value


def is_sensitive(spec: ToolSpec) -> bool:
    """A Sensitive Tool sends, writes or deletes: the trusted registration says so (the
    ``requires_approval`` flag, or a per-input predicate such as ``http.request``'s)."""
    return spec.sensitive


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
