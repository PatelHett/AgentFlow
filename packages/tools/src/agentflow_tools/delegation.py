"""Agent delegation primitives (ADR-025): pure code, no I/O.

A Supervisor calls another Agent Version as the Tool ``agent.<agent_name>``. The runtime that
does it lives in the worker (``AgentVersionExecutor``); the rules that must hold at every level
are here so that the API (publish) and the worker (run time) share one definition:

* the ancestor chain is kept by Agent id, so a different version of the same Agent is a cycle;
* one ``DelegationBudget`` (tool calls, tokens, time) is shared by the whole tree and the root's
  limits are the ceiling;
* typed errors with the codes the failure table names.

Nothing here reads a prompt: depth, cycle and budget checks cannot be changed by text.
"""

import time
import uuid
from dataclasses import dataclass, field
from decimal import Decimal

DELEGATE_PREFIX = "agent."
MAX_TASK_BYTES = 16 * 1024
MAX_RESULT_BYTES = 32 * 1024


def delegate_tool_name(agent_name: str) -> str:
    return f"{DELEGATE_PREFIX}{agent_name}"


class DelegationError(Exception):
    """Base of the typed delegation errors; ``code`` is the name in the ADR's failure table."""

    code = "DelegationError"


class DelegationDepthExceededError(DelegationError):
    code = "DelegationDepthExceeded"


class DelegationCycleError(DelegationError):
    code = "DelegationCycle"


class AgentVersionUnavailableDelegateError(DelegationError):
    code = "AgentVersionUnavailable"


class AgentBudgetExceededError(DelegationError):
    code = "AgentBudgetExceeded"


class SharedToolCallCapError(DelegationError):
    code = "AgentMaxToolCalls"


@dataclass(frozen=True)
class DelegationLevel:
    """One Agent in the call chain."""

    agent_id: uuid.UUID
    version_id: uuid.UUID
    name: str


def check_delegation(
    chain: tuple[DelegationLevel, ...], target_agent_id: uuid.UUID, depth_limit: int
) -> None:
    """Whether the last Agent of ``chain`` may delegate to ``target_agent_id``. The root is depth
    0; ``depth_limit`` is the root Agent Version's ``delegation_depth``."""
    depth = len(chain) - 1
    if depth >= depth_limit:
        raise DelegationDepthExceededError(
            f"delegation depth {depth + 1} would exceed the limit of {depth_limit}"
        )
    if any(level.agent_id == target_agent_id for level in chain):
        names = " > ".join(level.name for level in chain)
        raise DelegationCycleError(f"delegation cycle: {names}")


@dataclass
class DelegationBudget:
    """Shared by the root Agent and every delegate of one root Step."""

    max_tool_calls: int
    token_budget: int
    deadline: float  # time.monotonic()
    tool_calls: int = 0
    llm_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost: Decimal | None = field(default_factory=lambda: Decimal(0))

    @property
    def tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def remaining_tool_calls(self) -> int:
        return max(self.max_tool_calls - self.tool_calls, 0)

    def remaining_seconds(self) -> float:
        return max(self.deadline - time.monotonic(), 0.0)

    def count_tool_call(self) -> None:
        if self.tool_calls >= self.max_tool_calls:
            raise SharedToolCallCapError(
                f"the shared cap of {self.max_tool_calls} tool calls is used up "
                f"({self.tool_calls} made across all levels)"
            )
        self.tool_calls += 1

    def check_tokens(self) -> None:
        if self.tokens >= self.token_budget:
            raise AgentBudgetExceededError(
                f"the token budget of {self.token_budget} is used up ({self.tokens} used)"
            )

    def charge(
        self, prompt_tokens: int, completion_tokens: int, cost: Decimal | None
    ) -> None:
        self.llm_calls += 1
        self.prompt_tokens += prompt_tokens
        self.completion_tokens += completion_tokens
        self.cost = None if self.cost is None or cost is None else self.cost + cost
