"""The Agent Playground (ADR-020): run the Draft against a test input the user types.

* Read-only Tools run for real, count toward the organization's quotas (the run is a normal
  execution row, trigger ``playground``, with a step carrying the token usage) and are audited.
* A Sensitive Tool is NEVER executed here: the attempted call is recorded as "would have called"
  and the Agent receives a synthetic "not executed" result. No Approval is ever created.
* There is no Workflow and no scheduler or webhook path to this code.

The run happens in the API process (it is interactive and bounded by the Agent's own limits);
the worker's ``agent.run`` executor is the production path for Workflows.
"""

import asyncio
import dataclasses
import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from agentflow_agents import (
    Agent,
    AgentConfig,
    AgentError,
    AgentUsage,
    ToolAuditRecord,
    ToolCall,
    ToolDecision,
)
from agentflow_execution import ErrorType
from agentflow_llm import (
    LLMCapabilityError,
    LLMConfigurationError,
    LLMProviderResolver,
    RequestedProvider,
)
from agentflow_tools import (
    AuditEntry,
    ToolError,
    ToolIdentity,
    ToolRegistry,
    ToolRequest,
    ToolRunner,
    check_agent_tool_separation,
)
from agentflow_tools.agent_config import AgentSettings, effective_tools
from app.models import AgentDefinition
from app.models.enums import ActorType, ExecutionStatus, StepStatus, TriggerType
from app.repositories.agents import AgentRepository
from app.repositories.scoped import (
    AuditLogRepository,
    ExecutionStepRepository,
    OrgScope,
    ToolGrantRepository,
    WorkflowExecutionRepository,
)
from app.schemas.agents import PlaygroundResponse, PlaygroundToolCall, WouldHaveCalled
from app.services.agent_errors import PlaygroundUnavailableError
from app.services.auth import Clock
from app.services.authorization import Permission, require
from app.services.errors import NotFoundError, UnprocessableError
from app.services.quotas import QuotaService

NOT_EXECUTED = {
    "status": "not_executed",
    "note": "Playground: this Tool sends, writes or deletes, so it was not executed.",
}


class _AgentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input: str


class _AgentOutput(BaseModel):
    model_config = ConfigDict(extra="allow")


class _SessionPermissions:
    """The organization's Grants, read live from the database on every call."""

    def __init__(self, grants: ToolGrantRepository) -> None:
        self._grants = grants

    async def is_granted(self, organization_id: uuid.UUID, tool: str) -> bool:
        return tool in self._grants.names()

    async def granted_tools(self, organization_id: uuid.UUID) -> frozenset[str]:
        return self._grants.names()


class _SessionAudit:
    def __init__(self, audit: AuditLogRepository) -> None:
        self._audit = audit

    async def record(self, entry: AuditEntry) -> None:
        self._audit.add(
            actor_user_id=entry.actor_user_id,
            actor_type=ActorType.AGENT.value,
            action=f"tool.{entry.outcome}",
            resource_type="tool",
            details={
                "tool": entry.tool,
                "outcome": entry.outcome,
                "execution_id": str(entry.execution_id) if entry.execution_id else None,
                "reason": entry.reason,
                "arguments": entry.arguments,
                "playground": True,
            },
        )


class PlaygroundGateway:
    """The ``ToolGateway`` of a Playground run. Sensitivity comes from the trusted registration
    (``ToolRunner.needs_approval``), never from the prompt."""

    def __init__(
        self, runner: ToolRunner, identity: ToolIdentity, *, force_egress_approval: bool = False
    ) -> None:
        self._runner = runner
        self._identity = identity
        # ADR-031: with the separation override every egress call is a call that needs approval,
        # so the Playground records it as would-have-called instead of sending anything out
        self._force_egress_approval = force_egress_approval
        self.would_have_called: list[WouldHaveCalled] = []
        self._skipped: set[int] = set()  # ids of ToolCall objects that were not executed

    def _request(self, agent: str, call: ToolCall) -> ToolRequest:
        identity = dataclasses.replace(self._identity, actor="agent", node_id=agent)
        return ToolRequest(
            tool=call.tool,
            arguments=dict(call.arguments),
            identity=identity,
            force_egress_approval=self._force_egress_approval,
        )

    def executed(self, call: ToolCall) -> bool:
        return id(call) not in self._skipped

    async def authorize(self, agent: str, call: ToolCall) -> ToolDecision:
        try:
            await self._runner.authorize(self._request(agent, call))
        except ToolError as exc:
            return ToolDecision(allowed=False, reason=str(exc))
        return ToolDecision(allowed=True)

    async def invoke(self, agent: str, call: ToolCall) -> dict[str, Any]:
        request = self._request(agent, call)
        if await self._runner.needs_approval(request):
            self._skipped.add(id(call))
            self.would_have_called.append(
                WouldHaveCalled(tool=call.tool, arguments=dict(call.arguments))
            )
            return dict(NOT_EXECUTED)
        return await self._runner.run(request, audit=False)

    async def audit(self, agent: str, record: ToolAuditRecord) -> None:
        request = self._request(agent, record.call)
        if id(record.call) in self._skipped:
            await self._runner.record(
                request, "denied", reason="playground: sensitive tool not executed"
            )
            return
        await self._runner.record(request, record.outcome, reason=record.reason)


def _usage_details(usage: AgentUsage) -> dict[str, Any]:
    return {
        "llm_calls": usage.llm_calls,
        "prompt_tokens": usage.prompt_tokens,
        "completion_tokens": usage.completion_tokens,
        "estimated_cost_usd": (
            None if usage.estimated_cost_usd is None else str(usage.estimated_cost_usd)
        ),
        "llm_correlation_ids": usage.correlation_ids,
    }


class PlaygroundService:
    def __init__(
        self,
        session: Session,
        scope: OrgScope,
        clock: Clock,
        registry: ToolRegistry,
        resolver: LLMProviderResolver,
    ) -> None:
        self._db = session
        self._scope = scope
        self._clock = clock
        self._registry = registry
        self._resolver = resolver
        self._agents = AgentRepository(session, scope)
        self._executions = WorkflowExecutionRepository(session, scope)
        self._steps = ExecutionStepRepository(session, scope)
        self._grants = ToolGrantRepository(session, scope)
        self._audit = AuditLogRepository(session, scope)
        self._quotas = QuotaService(session, scope.organization_id, clock)

    def run(
        self, agent_id: uuid.UUID, text: str, trace_id: str | None = None
    ) -> PlaygroundResponse:
        require(self._scope, Permission.AGENT_WRITE)
        row = self._agents.get(agent_id)
        if row is None:
            raise NotFoundError("agent")
        if row.imported_unreviewed:  # ADR-030: imported Agents never run before a person publishes
            raise UnprocessableError("an imported Agent must be reviewed and published first")
        settings = self._settings(row)
        try:  # ADR-023: the Agent's model fields -> RequestedProvider
            resolved = self._resolver.resolve_llm_provider(
                self._scope.organization_id,
                RequestedProvider(provider=settings.provider, model=settings.model),
            )
        except LLMCapabilityError:
            raise UnprocessableError("the model lacks a required capability") from None
        except LLMConfigurationError:
            raise PlaygroundUnavailableError from None
        granted = self._grants.names()
        effective = effective_tools(settings.allowed_tools, granted)
        separation = check_agent_tool_separation(
            [self._registry.get(name) for name in effective], settings.private_egress_override
        )
        if not separation.allowed:  # the saved Draft is checked again, as at publish
            raise UnprocessableError(separation.reason or "tools cannot be combined")
        self._quotas.admit_execution()  # the same quotas as any Execution (ADR-017)

        started = self._clock()
        execution = self._executions.add(
            workflow_id=None,
            workflow_version_id=None,
            agent_id=agent_id,
            trigger_type=TriggerType.PLAYGROUND.value,
            temporal_workflow_id=f"playground-{uuid.uuid4()}",
            trace_id=trace_id,
            status=ExecutionStatus.RUNNING.value,
            input={"input": text},
            started_at=started,
            created_by_id=self._scope.user_id,
        )
        snapshot: dict[str, Any] = {
            "provider": resolved.provider_name,
            "model": resolved.model,
            "temperature": settings.temperature,
            "limits": settings.limits.model_dump(),
            "execution_mode": settings.execution_mode,
            "effective_tools": effective,
        }
        runner = ToolRunner(
            self._registry,
            _SessionPermissions(self._grants),
            _SessionAudit(self._audit),
        )
        gateway = PlaygroundGateway(
            runner,
            ToolIdentity(
                organization_id=self._scope.organization_id,
                actor="agent",
                execution_id=execution.id,
                actor_user_id=self._scope.user_id,
                authorized_tools=frozenset(settings.allowed_tools),
            ),
            force_egress_approval=separation.force_egress_approval,
        )
        limits = settings.limits
        agent = Agent(
            config=AgentConfig(
                name="playground",
                system_prompt=settings.system_prompt,
                task_prompt="Complete the task using the input.",
                allowed_tools=settings.allowed_tools,
                max_iterations=limits.max_tool_calls + 2,
                timeout_seconds=float(limits.timeout_seconds),
                tool_timeout_seconds=float(limits.timeout_seconds),
                model=resolved.model,
                temperature=settings.temperature,
                max_tool_calls=limits.max_tool_calls,
                max_retries=limits.max_retries,
            ),
            provider=resolved.provider,
            gateway=gateway,
            input_schema=_AgentInput,
            output_schema=_AgentOutput,
        )
        output: dict[str, Any] | None = None
        error: str | None = None
        error_type: str | None = None
        records: list[ToolAuditRecord] = []
        usage = AgentUsage()
        try:
            result = asyncio.run(agent.run({"input": text}, trace_id=trace_id))
            output, records, usage = result.output.model_dump(), result.tool_calls, result.usage
        except AgentError as exc:
            error, error_type = str(exc), type(exc).__name__
            if exc.state is not None:
                records, usage = exc.state.tool_calls, exc.state.usage
        calls = [
            PlaygroundToolCall(
                tool=r.call.tool, outcome=r.outcome, executed=gateway.executed(r.call)
            )
            for r in records
        ]
        failed = error is not None
        details = {
            "playground": True,
            "agent_id": str(agent_id),
            "settings_snapshot": snapshot,
            "would_have_called": [w.model_dump() for w in gateway.would_have_called],
            **_usage_details(usage),
        }
        error_body = (
            None if not failed else {"type": ErrorType.AGENT_FAILED.value, "message": error}
        )
        finished = self._clock()
        self._steps.add(
            execution_id=execution.id,
            node_id="playground",
            attempt=1,
            status=(StepStatus.FAILED if failed else StepStatus.COMPLETED).value,
            input={"input": text},
            output=output,
            error=error_body,
            details=details,
            started_at=started,
            finished_at=finished,
        )
        execution.status = (ExecutionStatus.FAILED if failed else ExecutionStatus.COMPLETED).value
        execution.output = output
        execution.error = error_body
        execution.finished_at = finished
        self._audit.record(
            "agent.playground",
            "agent",
            resource_id=agent_id,
            details={"execution_id": str(execution.id), "status": execution.status},
        )
        self._db.commit()
        return PlaygroundResponse(
            execution_id=execution.id,
            status=execution.status,
            output=output,
            error=error if failed else None,
            error_type=error_type,
            tool_calls=calls,
            would_have_called=gateway.would_have_called,
            settings_snapshot=snapshot,
        )

    @staticmethod
    def _settings(row: AgentDefinition) -> AgentSettings:
        try:
            return AgentSettings.model_validate(
                {**row.config, "name": row.name, "description": row.description or ""}
            )
        except ValueError:
            raise UnprocessableError("the Agent's configuration is not valid") from None
