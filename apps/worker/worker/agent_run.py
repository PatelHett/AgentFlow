"""The ``agent.run`` node executor (ADR-020).

It loads the Agent Version the node references (by id), checks it against the limits again, runs
the ADR-010 runtime inside the Agent's limits and records the exact Agent Version and the resolved
settings on the Step, so a run can be reproduced after the Agent is edited or archived.

Permissions are decided here by trusted code only: the effective tools are the Agent's tool list
intersected with the organization's Grants (re-checked by the tool registry on every call) and the
execution's authorization. A Sensitive Tool is enforced by ``ToolRunner`` (a call without an
approved Approval is refused); in Approval mode the step pauses for a person, in Autonomous mode
the call is denied. Nothing in the system prompt, a Message or a Tool output can change that.
"""

import dataclasses
import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from agentflow_agents import (
    Agent,
    AgentConfig,
    AgentError,
    AgentInvalidOutputError,
    AgentMaxIterationsError,
    AgentMaxToolCallsError,
    AgentProviderError,
    AgentTimeoutError,
    AgentToolError,
    AgentToolPermissionError,
    ToolAuditRecord,
    ToolCall,
    ToolDecision,
)
from agentflow_execution import ErrorType
from agentflow_llm import (
    LLMCapabilityError,
    LLMConfigurationError,
    LLMError,
    LLMProviderResolver,
    RequestedProvider,
)
from agentflow_tools import (
    ApprovalGrant,
    ApprovalRequiredError,
    ToolError,
    ToolIdentity,
    ToolRegistry,
    ToolRequest,
    ToolRunner,
    approval_arguments,
    check_agent_tool_separation,
)
from agentflow_tools.agent_config import AgentSettings, effective_tools
from worker.agent_versions import AgentVersionLoader
from worker.approvals import ApprovalNeeded, ApprovalNeededError
from worker.errors import NodeExecutionError
from worker.evaluation import EVALUATOR_BLOCKED_TOOLS, run_with_evaluator
from worker.registry import (
    AgentRunRequest,
    AgentRunResult,
    AgentVersionUnavailableError,
    _failed_usage,
    _usage_details,
)

DEFAULT_TASK = "Complete the task described in your instructions using the input."


class _AgentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input: dict[str, Any]
    upstream: dict[str, Any]
    inputs: dict[str, Any] = {}  # the node's References, resolved (ADR-019)


class _AgentOutput(BaseModel):
    model_config = ConfigDict(extra="allow")


class AgentRunGateway:
    """The ``ToolGateway`` of one ``agent.run`` step: every call goes through the registry's
    runner, which re-checks the organization Grant and the execution's authorization each time."""

    def __init__(
        self,
        runner: ToolRunner,
        identity: ToolIdentity,
        *,
        mode: str,
        connection_id: str | None,
        approval_request_id: uuid.UUID | None,
        force_egress_approval: bool = False,
    ) -> None:
        self._runner = runner
        self._identity = identity
        self._mode = mode
        self._connection_id = connection_id
        self._approval_request_id = approval_request_id
        # ADR-031: the Agent holds private-data and egress Tools by Owner/Admin override, so every
        # egress call needs an approved Approval
        self._force_egress_approval = force_egress_approval
        self.pending_approval: ApprovalNeeded | None = None
        self._details: dict[str, dict[str, Any]] = {}  # tool -> details of its last invoke

    def _request(self, agent: str, call: ToolCall) -> ToolRequest:
        identity = dataclasses.replace(self._identity, actor="agent", node_id=agent)
        return ToolRequest(
            tool=call.tool,
            arguments=dict(call.arguments),
            identity=identity,
            connection_id=self._connection_id,
            force_egress_approval=self._force_egress_approval,
            # the approved request of this step (ADR-014); the verifier checks it is bound to
            # exactly this execution, tool and arguments, and spends it once
            approval=(
                ApprovalGrant(token=str(self._approval_request_id))
                if self._approval_request_id is not None
                else None
            ),
        )

    async def authorize(self, agent: str, call: ToolCall) -> ToolDecision:
        request = self._request(agent, call)
        try:
            await self._runner.authorize(request)
            if self._mode == "autonomous" and await self._runner.needs_approval(request):
                return ToolDecision(
                    allowed=False,
                    reason=f"tool {call.tool!r} is sensitive and this Agent is Autonomous",
                )
        except ToolError as exc:
            return ToolDecision(allowed=False, reason=str(exc))
        return ToolDecision(allowed=True)

    async def invoke(self, agent: str, call: ToolCall) -> dict[str, Any]:
        request = self._request(agent, call)
        try:
            run = await self._runner.run_metered(request, audit=False)
            self._details[call.tool] = run.audit_details
            return run.output
        except ApprovalRequiredError:
            # the approver sees the complete arguments (secrets redacted); too large -> error
            view = approval_arguments(call.tool, dict(call.arguments))
            self.pending_approval = ApprovalNeeded(
                kind="tool_call",
                tool=call.tool,
                arguments=view.shown,
                arguments_digest=view.digest,
                arguments_size_bytes=view.size_bytes,
            )
            raise

    async def audit(self, agent: str, record: ToolAuditRecord) -> None:
        await self._runner.record(
            self._request(agent, record.call),
            record.outcome,
            reason=record.reason,
            details=self._details.pop(record.call.tool, None),
        )


def _snapshot(
    settings: AgentSettings, resolved_provider: str, resolved_model: str, effective: list[str]
) -> dict[str, Any]:
    return {
        "provider": resolved_provider,
        "model": resolved_model,
        "temperature": settings.temperature,
        "limits": settings.limits.model_dump(exclude_none=True),
        "execution_mode": settings.execution_mode,
        "effective_tools": effective,
    }


def _tool_call_details(records: list[ToolAuditRecord]) -> list[dict[str, Any]]:
    """The Tool calls of a run as ADR-032's inspector reads them (``details.tool_calls``)."""
    return [
        {
            "name": r.call.tool,
            "arguments": dict(r.call.arguments),
            "error": None if r.outcome == "succeeded" else (r.reason or r.outcome),
        }
        for r in records
    ]


class AgentVersionExecutor:
    """The ``agent.run`` executor (``AgentVersionRunner``, ADR-019). The handler built around it
    resolves the node's References; this loads the Agent Version by id and runs it."""

    def __init__(
        self,
        versions: AgentVersionLoader,
        resolver: LLMProviderResolver,
        runner: ToolRunner,
    ) -> None:
        self._versions = versions
        self._resolver = resolver
        self._runner = runner

    @property
    def _registry(self) -> ToolRegistry:
        return self._runner.registry

    async def run(self, request: AgentRunRequest) -> AgentRunResult:
        if request.evaluator is not None and request.role == "agent":
            return await run_with_evaluator(self, request)  # ADR-027: a bounded loop over run()
        try:
            version_id = uuid.UUID(request.agent_version_id)
        except ValueError:
            raise AgentVersionUnavailableError(request.agent_version_id) from None
        record = await self._versions.load(request.organization_id, version_id)  # by id only
        if record is None:
            raise AgentVersionUnavailableError(request.agent_version_id)
        try:
            settings = AgentSettings.model_validate(record.config)  # limits re-checked at run time
        except ValidationError:
            raise NodeExecutionError(
                ErrorType.AGENT_FAILED, "Agent Version configuration is not valid"
            ) from None
        try:  # ADR-023: the Agent Version's model fields -> RequestedProvider
            resolved = self._resolver.resolve_llm_provider(
                request.organization_id,
                RequestedProvider(provider=settings.provider, model=settings.model),
            )
        except (LLMConfigurationError, LLMCapabilityError):
            raise NodeExecutionError(
                ErrorType.AGENT_FAILED, "the Agent's model provider is not available"
            ) from None

        if request.role == "evaluator":  # ADR-027: decided here, whatever the Agent Version says
            settings = settings.model_copy(
                update={
                    "execution_mode": "autonomous",  # a sensitive Tool is denied, never an Approval
                    "allowed_tools": [
                        t for t in settings.allowed_tools if t not in EVALUATOR_BLOCKED_TOOLS
                    ],
                    "limits": settings.limits.model_copy(update={"delegation_depth": 0}),
                }
            )
        granted = await self._runner.permissions.granted_tools(request.organization_id)
        effective = effective_tools(settings.allowed_tools, granted)
        separation = check_agent_tool_separation(  # ADR-031, checked again at run time
            [self._registry.get(name) for name in effective if name in self._registry.names()],
            settings.private_egress_override,
        )
        if not separation.allowed:
            raise NodeExecutionError(ErrorType.AGENT_FAILED, separation.reason or "tools mixed")
        snapshot = {
            "agent_version_id": str(record.id),
            "agent_id": str(record.agent_id),
            "agent_version": record.version,
            "settings_snapshot": _snapshot(
                settings, resolved.provider_name, resolved.model or settings.model, effective
            ),
        }
        gateway = AgentRunGateway(
            self._runner,
            ToolIdentity(
                organization_id=request.organization_id,
                actor="agent",
                execution_id=request.execution_id,
                node_id=request.node_id,
                agent_version_id=str(record.id),  # the audit names the exact Agent Version
                authorized_tools=frozenset(settings.allowed_tools),  # execution authorization
            ),
            mode=settings.execution_mode,
            connection_id=request.connection_id,
            approval_request_id=request.approval_request_id,
            force_egress_approval=separation.force_egress_approval,
        )
        limits = settings.limits
        budget = request.budget  # ADR-027: every attempt and Evaluator call draws from one pool
        if budget is not None:
            budget.bind(limits)
        tool_cap = limits.max_tool_calls if budget is None else budget.remaining_tool_calls()
        seconds = float(limits.timeout_seconds if budget is None else budget.remaining_seconds())
        agent = Agent(
            config=AgentConfig(
                name=request.node_id,
                system_prompt=settings.system_prompt,
                task_prompt=request.task or DEFAULT_TASK,
                allowed_tools=settings.allowed_tools,  # per call, the runner checks live Grants
                # a tool call is one iteration; one more for the final answer, one so that the
                # tool-call cap (a typed error of its own) is what stops a looping Agent
                max_iterations=tool_cap + 2,
                timeout_seconds=seconds,
                tool_timeout_seconds=seconds,  # the Tool's own timeout rules
                model=resolved.model or settings.model,
                temperature=settings.temperature,
                max_tool_calls=tool_cap,
                max_retries=limits.max_retries,
                input_source=request.input_source,
            ),
            provider=resolved.provider,
            gateway=gateway,
            input_schema=_AgentInput,
            output_schema=request.output_model or _AgentOutput,
        )
        try:
            result = await agent.run(
                {
                    "input": request.trigger_input,
                    "upstream": request.upstream,
                    "inputs": request.inputs,
                },
                trace_id=request.trace_id,
            )
        except AgentToolError as exc:
            if gateway.pending_approval is not None:
                raise ApprovalNeededError(
                    gateway.pending_approval.model_copy(update={"context": request.upstream})
                ) from exc
            cause = exc.__cause__
            if isinstance(cause, ToolError) and cause.outcome == "denied":
                raise _failure(
                    ErrorType.TOOL_DENIED, str(cause), "ToolDenied", snapshot, exc
                ) from exc
            raise _failure(
                ErrorType.AGENT_FAILED, str(exc), "AgentToolError", snapshot, exc
            ) from exc
        except AgentToolPermissionError as exc:
            raise _failure(ErrorType.TOOL_DENIED, str(exc), "ToolDenied", snapshot, exc) from exc
        except AgentMaxToolCallsError as exc:
            raise _failure(
                ErrorType.AGENT_FAILED, str(exc), "AgentMaxToolCalls", snapshot, exc
            ) from exc
        except AgentTimeoutError as exc:
            raise _failure(
                ErrorType.AGENT_FAILED, str(exc), "AgentTimeout", snapshot, exc, retryable=True
            ) from exc
        except AgentProviderError as exc:
            raise _failure(
                ErrorType.AGENT_FAILED,
                str(exc),
                "AgentProviderError",
                snapshot,
                exc,
                retryable=True,
            ) from exc
        except AgentInvalidOutputError as exc:
            # the message never carries the raw model output
            raise _failure(
                ErrorType.AGENT_FAILED, str(exc), "AgentInvalidOutput", snapshot, exc
            ) from exc
        except AgentMaxIterationsError as exc:
            raise _failure(
                ErrorType.AGENT_FAILED, str(exc), "AgentMaxIterations", snapshot, exc
            ) from exc
        except (AgentError, LLMError) as exc:
            raise _failure(ErrorType.AGENT_FAILED, str(exc), "AgentError", snapshot, exc) from exc
        return AgentRunResult(
            output=result.output.model_dump(),
            details={
                **snapshot,
                **_usage_details(result.usage),
                "model": resolved.model or settings.model,
                "tool_calls": _tool_call_details(result.tool_calls),
            },
        )


def _failure(
    error_type: ErrorType,
    message: str,
    code: str,
    snapshot: dict[str, Any],
    exc: Exception,
    *,
    retryable: bool = False,
) -> NodeExecutionError:
    state = getattr(exc, "state", None)
    calls = _tool_call_details(state.tool_calls) if state is not None else []
    details = {**snapshot, "error_code": code, "tool_calls": calls, **(_failed_usage(exc) or {})}
    return NodeExecutionError(error_type, message, retryable=retryable, details=details)
