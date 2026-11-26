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
from agentflow_llm import LLMError
from agentflow_tools import (
    ApprovalGrant,
    ApprovalRequiredError,
    ToolError,
    ToolIdentity,
    ToolRequest,
    ToolRunner,
    approval_arguments,
)
from agentflow_tools.agent_config import (
    AgentSettings,
    ProviderResolver,
    ProviderUnavailableError,
    effective_tools,
)
from worker.agent_versions import AgentVersionLoader
from worker.approvals import ApprovalNeeded, ApprovalNeededError
from worker.errors import NodeExecutionError
from worker.registry import NodeContext, NodeHandler, NodeResult, _failed_usage, _usage_details

DEFAULT_TASK = "Complete the task described in your instructions using the input."


class _AgentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input: dict[str, Any]
    upstream: dict[str, Any]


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
    ) -> None:
        self._runner = runner
        self._identity = identity
        self._mode = mode
        self._connection_id = connection_id
        self._approval_request_id = approval_request_id
        self.pending_approval: ApprovalNeeded | None = None

    def _request(self, agent: str, call: ToolCall) -> ToolRequest:
        identity = dataclasses.replace(self._identity, actor="agent", node_id=agent)
        return ToolRequest(
            tool=call.tool,
            arguments=dict(call.arguments),
            identity=identity,
            connection_id=self._connection_id,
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
            return await self._runner.run(request, audit=False)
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
            self._request(agent, record.call), record.outcome, reason=record.reason
        )


def _snapshot(
    settings: AgentSettings, resolved_provider: str, resolved_model: str, effective: list[str]
) -> dict[str, Any]:
    return {
        "provider": resolved_provider,
        "model": resolved_model,
        "temperature": settings.temperature,
        "limits": settings.limits.model_dump(),
        "execution_mode": settings.execution_mode,
        "effective_tools": effective,
    }


def make_agent_run_handler(
    versions: AgentVersionLoader, resolver: ProviderResolver, runner: ToolRunner
) -> NodeHandler:
    async def agent_run_handler(ctx: NodeContext) -> NodeResult:
        config = ctx.node.config
        raw_id = config.get("agent_version_id")
        try:
            version_id = uuid.UUID(str(raw_id))
        except ValueError:
            raise NodeExecutionError(
                ErrorType.AGENT_FAILED, f"node {ctx.node.id!r} names no valid Agent Version"
            ) from None
        record = await versions.load(ctx.organization_id, version_id)  # by id, never by name
        if record is None:
            raise NodeExecutionError(ErrorType.AGENT_FAILED, "Agent Version not found")
        try:
            settings = AgentSettings.model_validate(record.config)  # limits re-checked at run time
        except ValidationError:
            raise NodeExecutionError(
                ErrorType.AGENT_FAILED, "Agent Version configuration is not valid"
            ) from None
        try:
            resolved = resolver.resolve(ctx.organization_id, settings.provider, settings.model)
        except ProviderUnavailableError:
            raise NodeExecutionError(
                ErrorType.AGENT_FAILED, "the Agent's model provider is not available"
            ) from None
        if resolved.llm is None:
            raise NodeExecutionError(ErrorType.AGENT_FAILED, "no LLM provider is configured")

        granted = await runner.permissions.granted_tools(ctx.organization_id)
        effective = effective_tools(settings.allowed_tools, granted)
        snapshot = {
            "agent_version_id": str(record.id),
            "agent_id": str(record.agent_id),
            "agent_version": record.version,
            "settings_snapshot": _snapshot(settings, resolved.provider, resolved.model, effective),
        }
        connection_id = config.get("connection_id")
        gateway = AgentRunGateway(
            runner,
            ToolIdentity(
                organization_id=ctx.organization_id,
                actor="agent",
                execution_id=ctx.execution_id,
                node_id=ctx.node.id,
                authorized_tools=frozenset(settings.allowed_tools),  # execution authorization
            ),
            mode=settings.execution_mode,
            connection_id=connection_id if isinstance(connection_id, str) else None,
            approval_request_id=ctx.approval_request_id,
        )
        limits = settings.limits
        task = config.get("task")
        agent = Agent(
            config=AgentConfig(
                name=ctx.node.id,
                system_prompt=settings.system_prompt,
                task_prompt=task if isinstance(task, str) and task else DEFAULT_TASK,
                allowed_tools=settings.allowed_tools,  # per call, the runner checks live Grants
                # a tool call is one iteration; one more for the final answer, one so that the
                # tool-call cap (a typed error of its own) is what stops a looping Agent
                max_iterations=limits.max_tool_calls + 2,
                timeout_seconds=float(limits.timeout_seconds),
                tool_timeout_seconds=float(limits.timeout_seconds),  # the Tool's own timeout rules
                model=resolved.model,
                temperature=settings.temperature,
                max_tool_calls=limits.max_tool_calls,
                max_retries=limits.max_retries,
            ),
            provider=resolved.llm,
            gateway=gateway,
            input_schema=_AgentInput,
            output_schema=_AgentOutput,
        )
        try:
            result = await agent.run(
                {"input": ctx.trigger_input, "upstream": ctx.upstream}, trace_id=ctx.trace_id
            )
        except AgentToolError as exc:
            if gateway.pending_approval is not None:
                raise ApprovalNeededError(
                    gateway.pending_approval.model_copy(update={"context": ctx.upstream})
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
        return NodeResult(
            output=result.output.model_dump(),
            details={**snapshot, **_usage_details(result.usage)},
        )

    return agent_run_handler


def _failure(
    error_type: ErrorType,
    message: str,
    code: str,
    snapshot: dict[str, Any],
    exc: Exception,
    *,
    retryable: bool = False,
) -> NodeExecutionError:
    details = {**snapshot, "error_code": code, **(_failed_usage(exc) or {})}
    return NodeExecutionError(error_type, message, retryable=retryable, details=details)
