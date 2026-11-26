"""The ADR-031 separation rule for one Agent: private-data Tools and Egress Tools do not mix.

Pure functions over tool labels, no I/O. The Agent publish path (ADR-020) calls
``check_agent_tool_separation`` (or ``require_separation``) with the Agent Version's allowed Tools
and the Owner/Admin override flag. A Delegation chain (ADR-025) is one Agent for this rule: the
caller passes the union of the Tools of every Agent in the chain.

With the override, the Agent may hold both, and every call to an Egress Tool needs an Approval:
the runner enforces that when the request carries ``force_egress_approval``.

What this does not cover: what the model composes at run time from data it read (only the
capability rule helps there), Private Data typed in as a literal, channels that are not Egress
Tools, and a person approving a bad call. See ADR-031 "What is NOT protected".
"""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from agentflow_tools.errors import PrivateDataEgressBlocked


class LabelledTool(Protocol):
    """A ``ToolSpec`` or a ``ToolDescriptor``."""

    @property
    def name(self) -> str: ...
    @property
    def private_data(self) -> bool: ...
    @property
    def egress(self) -> bool: ...


@dataclass(frozen=True)
class SeparationDecision:
    allowed: bool
    private_tools: tuple[str, ...]
    egress_tools: tuple[str, ...]
    force_egress_approval: bool  # the override is in use: every egress call needs an Approval
    reason: str | None = None


def check_agent_tool_separation(
    tools: Iterable[LabelledTool], override: bool
) -> SeparationDecision:
    """Whether one Agent (or one Delegation chain) may hold ``tools``."""
    held = list(tools)
    private = tuple(sorted({t.name for t in held if t.private_data}))
    egress = tuple(sorted({t.name for t in held if t.egress}))
    if not (private and egress):
        return SeparationDecision(True, private, egress, False)
    if override:
        return SeparationDecision(True, private, egress, True)
    return SeparationDecision(
        False,
        private,
        egress,
        False,
        "An agent cannot hold both a private-data tool and an egress tool without the "
        f"Owner/Admin override (private: {', '.join(private)}; egress: {', '.join(egress)}).",
    )


def require_separation(tools: Iterable[LabelledTool], override: bool) -> SeparationDecision:
    """Like ``check_agent_tool_separation`` but raises ``PrivateDataEgressBlocked``."""
    decision = check_agent_tool_separation(tools, override)
    if not decision.allowed:
        raise PrivateDataEgressBlocked("Private data cannot be sent to this tool.")
    return decision
