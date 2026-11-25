from __future__ import annotations

from pydantic import ValidationError

from agentflow_agents.models import AgentRunState


def describe_problems(exc: ValidationError) -> str:
    """Field paths and error types only: input values may be sensitive."""
    return "; ".join(
        f"{'.'.join(str(p) for p in e['loc']) or '<root>'}: {e['type']}" for e in exc.errors()
    )


class AgentError(Exception):
    """Base class of every error the runtime raises.

    ``state`` is a serializable snapshot (usage, iterations, tool audit) taken when the run
    stopped, so the surrounding workflow engine can persist a failed run too. It is ``None``
    only when the run never started (malformed input).
    """

    def __init__(self, message: str, *, state: AgentRunState | None = None) -> None:
        super().__init__(message)
        self.state = state


class AgentInputError(AgentError):
    """The agent input does not match the input schema."""


class AgentInvalidOutputError(AgentError):
    """The model's reply or final output does not validate against the expected schema."""


class AgentToolPermissionError(AgentError):
    """A tool call was denied (not in the agent's allowed list, or refused by the gateway)."""

    def __init__(self, message: str, *, tool: str, state: AgentRunState | None = None) -> None:
        super().__init__(message, state=state)
        self.tool = tool


class AgentToolTimeoutError(AgentError):
    """A tool invocation exceeded the per-tool timeout."""

    def __init__(self, message: str, *, tool: str, state: AgentRunState | None = None) -> None:
        super().__init__(message, state=state)
        self.tool = tool


class AgentToolError(AgentError):
    """A tool invocation failed."""

    def __init__(self, message: str, *, tool: str, state: AgentRunState | None = None) -> None:
        super().__init__(message, state=state)
        self.tool = tool


class AgentMaxIterationsError(AgentError):
    """The model did not produce a final output within ``max_iterations`` reasoning steps."""


class AgentTimeoutError(AgentError):
    """The run exceeded its overall timeout."""


class AgentProviderError(AgentError):
    """The LLM provider failed (after its own retries)."""
