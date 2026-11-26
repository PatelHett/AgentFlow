"""The ``agentflow_agents.ToolGateway`` implementation backed by the tool registry.

One gateway serves one agent run of one execution. The agent runtime authorizes, invokes and then
reports every attempt to ``audit``, so ``invoke`` runs the tool without writing its own audit
record: each attempt ends up in the audit trail exactly once.
"""

import dataclasses
from typing import Any

from agentflow_agents import ToolAuditRecord, ToolCall, ToolDecision
from agentflow_tools.errors import ToolError
from agentflow_tools.memory import StepMemoryState
from agentflow_tools.ports import ToolIdentity, ToolRequest
from agentflow_tools.runner import ToolRunner


class RegistryToolGateway:
    def __init__(
        self,
        runner: ToolRunner,
        identity: ToolIdentity,
        *,
        connection_id: str | None = None,
        force_egress_approval: bool = False,
    ) -> None:
        self._runner = runner
        self._identity = identity
        self._connection_id = connection_id
        # ADR-031: the Agent Version holds private-data and egress Tools by Owner/Admin override
        self._force_egress_approval = force_egress_approval
        self._details: dict[str, dict[str, Any]] = {}  # tool -> details of its last invoke
        self._memory = StepMemoryState()  # ADR-026

    def _request(self, agent: str, call: ToolCall) -> ToolRequest:
        identity = dataclasses.replace(self._identity, actor="agent", node_id=agent)
        return ToolRequest(
            tool=call.tool,
            arguments=dict(call.arguments),
            identity=identity,
            connection_id=self._connection_id,
            force_egress_approval=self._force_egress_approval,
            source_labels=self._memory.labels,
        )

    async def authorize(self, agent: str, call: ToolCall) -> ToolDecision:
        try:
            await self._runner.authorize(self._request(agent, call))
        except ToolError as exc:
            return ToolDecision(allowed=False, reason=str(exc))
        return ToolDecision(allowed=True)

    async def invoke(self, agent: str, call: ToolCall) -> dict[str, Any]:
        run = await self._runner.run_metered(self._request(agent, call), audit=False)
        self._details[call.tool] = run.audit_details
        self._memory.observe(call.tool, run.output)
        return run.output

    async def audit(self, agent: str, record: ToolAuditRecord) -> None:
        await self._runner.record(
            self._request(agent, record.call),
            record.outcome,
            reason=record.reason,
            details=self._details.pop(record.call.tool, None),
        )
