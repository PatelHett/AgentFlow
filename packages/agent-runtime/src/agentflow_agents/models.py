from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agentflow_llm import Usage
from agentflow_llm.untrusted import Source


class AgentConfig(BaseModel):
    """Static configuration of one agent: prompts, the tools it may use and its limits."""

    model_config = ConfigDict(frozen=True)

    name: str = Field(min_length=1)
    system_prompt: str
    task_prompt: str
    allowed_tools: list[str] = Field(default_factory=list)
    max_iterations: int = Field(default=5, ge=1)  # LLM reasoning steps per run
    timeout_seconds: float = Field(default=60.0, gt=0)  # overall wall-clock bound for a run
    tool_timeout_seconds: float = Field(default=10.0, gt=0)  # bound per tool invocation
    model: str | None = None  # None -> the provider's default model
    temperature: float | None = None  # None -> the provider's default
    # ADR-020 Agent limits. None / 0 keep the historical behaviour (no tool-call cap, no retry).
    max_tool_calls: int | None = Field(default=None, ge=0)  # tool calls attempted per run
    max_retries: int = Field(default=0, ge=0)  # malformed output / transient provider errors only
    # ADR-031 label of the run input in the prompt: "webhook" when a signed request started the run
    input_source: Source = "tool_output"


class AgentUsage(BaseModel):
    """Token and cost usage aggregated across every LLM call of a run."""

    llm_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    estimated_cost_usd: Decimal | None = Decimal(0)  # None once any call had an unknown price
    correlation_ids: list[str] = Field(default_factory=list)  # one per LLM call, in order

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def plus(self, call: Usage, correlation_id: str | None = None) -> AgentUsage:
        """A new total including one more LLM call (cost stays unknown once any price is)."""
        cost = (
            None
            if self.estimated_cost_usd is None or call.estimated_cost_usd is None
            else self.estimated_cost_usd + call.estimated_cost_usd
        )
        return AgentUsage(
            llm_calls=self.llm_calls + 1,
            prompt_tokens=self.prompt_tokens + call.prompt_tokens,
            completion_tokens=self.completion_tokens + call.completion_tokens,
            estimated_cost_usd=cost,
            correlation_ids=[*self.correlation_ids, *([correlation_id] if correlation_id else [])],
        )


class AgentStep(BaseModel):
    """What the model answers on each reasoning step: call one tool, or give the final output."""

    action: Literal["tool", "final"]
    tool: str | None = None
    arguments: dict[str, Any] = Field(default_factory=dict)
    output: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _action_has_its_payload(self) -> AgentStep:
        if self.action == "tool" and not self.tool:
            raise ValueError("a tool step needs a tool name")
        if self.action == "final" and self.output is None:
            raise ValueError("a final step needs an output")
        return self


class ToolCall(BaseModel):
    model_config = ConfigDict(frozen=True)

    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)


ToolOutcome = Literal["succeeded", "denied", "timed_out", "failed"]


class ToolAuditRecord(BaseModel):
    """One tool invocation attempt as reported to the gateway's audit hook."""

    agent: str
    call: ToolCall
    outcome: ToolOutcome
    reason: str | None = None


class ContentTruncation(BaseModel):
    """Untrusted Content cut to its prompt cap (ADR-031): the ``content_truncated`` event."""

    source: str
    item_id: str
    original_chars: int
    omitted_chars: int


class AgentRunState(BaseModel):
    """Serializable snapshot of a run, successful or not, for the surrounding engine to persist."""

    agent: str
    status: Literal["succeeded", "failed"]
    iterations: int = 0
    usage: AgentUsage = Field(default_factory=AgentUsage)
    tool_calls: list[ToolAuditRecord] = Field(default_factory=list)
    content_truncated: list[ContentTruncation] = Field(default_factory=list)
    error_type: str | None = None
    error_message: str | None = None


class AgentRunResult[O: BaseModel](BaseModel):
    """Serializable outcome of a successful run."""

    status: Literal["succeeded"] = "succeeded"
    output: O
    iterations: int
    usage: AgentUsage
    tool_calls: list[ToolAuditRecord] = Field(default_factory=list)
    content_truncated: list[ContentTruncation] = Field(default_factory=list)
