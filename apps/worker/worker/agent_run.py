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
import json
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from agentflow_agents import (
    Agent,
    AgentConfig,
    AgentError,
    AgentInternalError,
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
    LLMProvider,
    LLMProviderResolver,
    LLMRequest,
    LLMResponse,
    RequestedProvider,
    StreamChunk,
    StructuredResponse,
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
from agentflow_tools.delegation import (
    MAX_RESULT_BYTES,
    MAX_TASK_BYTES,
    AgentBudgetExceededError,
    DelegationBudget,
    DelegationError,
    DelegationLevel,
    SharedToolCallCapError,
    check_delegation,
    delegate_tool_name,
)
from agentflow_tools.memory import StepMemoryState
from worker.agent_versions import AgentVersionLoader, AgentVersionRecord
from worker.approvals import ApprovalNeeded, ApprovalNeededError
from worker.errors import NodeExecutionError
from worker.evaluation import EVALUATOR_BLOCKED_PREFIX, run_with_evaluator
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
        self._memory = StepMemoryState()  # ADR-026: source labels and read budget of this step
        self._details: dict[str, dict[str, Any]] = {}  # tool -> details of its last invoke

    def _request(self, agent: str, call: ToolCall) -> ToolRequest:
        identity = dataclasses.replace(self._identity, actor="agent", node_id=agent)
        return ToolRequest(
            tool=call.tool,
            arguments=dict(call.arguments),
            identity=identity,
            connection_id=self._connection_id,
            force_egress_approval=self._force_egress_approval,
            source_labels=self._memory.labels,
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
            self._memory.observe(call.tool, run.output)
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


def _tool_call_details(
    records: list[ToolAuditRecord], nested: dict[int, dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """The Tool calls of a run as ADR-032's inspector reads them (``details.tool_calls``). A
    Delegation carries the whole delegate run under ``delegate`` (ADR-025)."""
    calls: list[dict[str, Any]] = []
    for r in records:
        entry: dict[str, Any] = {
            "name": r.call.tool,
            "arguments": dict(r.call.arguments),
            "error": None if r.outcome == "succeeded" else (r.reason or r.outcome),
        }
        if nested is not None and id(r) in nested:
            entry["delegate"] = nested[id(r)]
        calls.append(entry)
    return calls


# -- delegation (ADR-025) ----------------------------------------------------------------------

# A delegate failing like this ends the root Step; any other failure is an error Tool result.
_FATAL_CODES = frozenset({"AgentMaxToolCalls", "AgentBudgetExceeded", "AgentTimeout"})


@dataclasses.dataclass(frozen=True)
class _Level:
    """Where one run sits in the Delegation tree. The budget is the root's and is shared."""

    chain: tuple[DelegationLevel, ...]  # root ... this Agent
    budget: DelegationBudget
    depth_limit: int  # the root Agent Version's delegation_depth
    force_egress_approval: bool
    autonomous: bool  # an Autonomous Supervisor's delegates run Autonomous too
    root_node: str

    @property
    def depth(self) -> int:
        return len(self.chain) - 1


@dataclasses.dataclass(frozen=True)
class _Delegate:
    tool: str
    version_id: uuid.UUID
    record: AgentVersionRecord | None  # None: missing or not loadable
    name: str


class _DelegateFatalError(Exception):
    """A delegate failed in a way that ends the root Step (cap, budget, timeout)."""

    def __init__(self, error: NodeExecutionError, code: str) -> None:
        super().__init__(str(error))
        self.error = error
        self.code = code


class _MeteredProvider:
    """Charges every LLM call of every level to the root's shared token budget (ADR-025) and
    refuses the next call once it is used up."""

    def __init__(self, inner: LLMProvider, budget: DelegationBudget) -> None:
        self._inner = inner
        self._budget = budget

    def _charge(self, response: LLMResponse) -> None:
        usage = response.usage
        self._budget.charge(usage.prompt_tokens, usage.completion_tokens, usage.estimated_cost_usd)

    async def complete(self, request: LLMRequest) -> LLMResponse:
        self._budget.check_tokens()
        response = await self._inner.complete(request)
        self._charge(response)
        return response

    async def complete_structured[T: BaseModel](
        self, request: LLMRequest, schema: type[T]
    ) -> StructuredResponse[T]:
        self._budget.check_tokens()
        structured = await self._inner.complete_structured(request, schema)
        self._charge(structured.response)
        return structured

    def stream(self, request: LLMRequest) -> AsyncIterator[StreamChunk]:
        return self._inner.stream(request)


def _usage_of(details: dict[str, Any]) -> dict[str, Any]:
    keys = ("llm_calls", "prompt_tokens", "completion_tokens", "estimated_cost_usd")
    return {k: details[k] for k in keys if k in details}


def _nested_record(
    level: _Level,
    delegate: _Delegate,
    details: dict[str, Any],
    *,
    result: object = None,
    error: tuple[str, str] | None = None,
) -> dict[str, Any]:
    """One delegate run as it is stored under the parent's Tool call."""
    return {
        "agent_version_id": str(delegate.version_id),
        "agent_id": str(delegate.record.agent_id) if delegate.record else None,
        "name": delegate.name,
        "depth": level.depth + 1,
        "status": "succeeded" if error is None else "failed",
        "model": details.get("model"),
        **_usage_of(details),
        "tool_calls": details.get("tool_calls", []),
        "result": result,
        "error": None if error is None else {"code": error[0], "message": error[1]},
    }


class DelegatingGateway(AgentRunGateway):
    """``AgentRunGateway`` plus the ``agent.<name>`` Delegation Tools of one Agent Version. Every
    call at every level counts against the root's shared tool-call cap; a Delegation is one call
    on its parent."""

    def __init__(
        self,
        runner: ToolRunner,
        identity: ToolIdentity,
        *,
        mode: str,
        connection_id: str | None,
        approval_request_id: uuid.UUID | None,
        force_egress_approval: bool,
        executor: "AgentVersionExecutor",
        level: _Level,
        delegates: dict[str, _Delegate],
        request: AgentRunRequest,
    ) -> None:
        super().__init__(
            runner,
            identity,
            mode=mode,
            connection_id=connection_id,
            approval_request_id=approval_request_id,
            force_egress_approval=force_egress_approval,
        )
        self._executor = executor
        self._level = level
        self._delegates = delegates
        self._request_in = request
        self.nested: dict[int, dict[str, Any]] = {}  # id(ToolAuditRecord) -> delegate run
        self._last_nested: dict[str, Any] | None = None

    def _chain_info(self, tool: str) -> dict[str, Any] | None:
        chain = [str(level.version_id) for level in self._level.chain]
        delegate = self._delegates.get(tool)
        if delegate is not None:
            return {
                "root_step": self._level.root_node,
                "parent": chain[-1],
                "depth": self._level.depth + 1,
                "agent_version_id": str(delegate.version_id),
                "chain": [*chain, str(delegate.version_id)],
            }
        if self._level.depth == 0:
            return None
        return {
            "root_step": self._level.root_node,
            "parent": chain[-2],
            "depth": self._level.depth,
            "agent_version_id": chain[-1],
            "chain": chain,
        }

    async def authorize(self, agent: str, call: ToolCall) -> ToolDecision:
        if call.tool in self._delegates:  # the Supervisor holds the Tool; the checks run on invoke
            return ToolDecision(allowed=True)
        return await super().authorize(agent, call)

    async def invoke(self, agent: str, call: ToolCall) -> dict[str, Any]:
        self._level.budget.count_tool_call()  # shared cap; a Delegation counts as one call
        delegate = self._delegates.get(call.tool)
        if delegate is None:
            return await super().invoke(agent, call)
        return await self._delegate(delegate, call)

    def _error_result(self, delegate: _Delegate, code: str, message: str) -> dict[str, Any]:
        self._last_nested = _nested_record(self._level, delegate, {}, error=(code, message))
        return {"status": "error", "error_code": code, "result": message}

    async def _delegate(self, delegate: _Delegate, call: ToolCall) -> dict[str, Any]:
        level = self._level
        task = call.arguments.get("task")
        context = call.arguments.get("context", {})
        if (
            not isinstance(task, str)
            or not isinstance(context, dict)
            or set(call.arguments) - {"task", "context"}
            or len(task.encode()) + len(json.dumps(context, default=str).encode()) > MAX_TASK_BYTES
        ):
            return self._error_result(
                delegate, "InvalidDelegationInput", "input is {task: string, context?: object}"
            )
        record = delegate.record
        if record is None or record.archived:
            return self._error_result(
                delegate,
                "AgentVersionUnavailable",
                f"Agent Version {delegate.version_id} is unavailable",
            )
        try:
            check_delegation(level.chain, record.agent_id, level.depth_limit)
        except DelegationError as exc:
            return self._error_result(delegate, exc.code, str(exc))
        level.budget.check_tokens()  # remaining budget above zero (fatal when not)
        child = dataclasses.replace(
            level,
            chain=(*level.chain, DelegationLevel(record.agent_id, record.id, delegate.name)),
        )
        child_request = dataclasses.replace(
            self._request_in,
            node_id=f"{level.root_node}>{delegate.name}",
            agent_version_id=str(delegate.version_id),
            inputs={},
            trigger_input={"task": task, "context": context},  # untrusted for the delegate
            upstream={},
            task=None,
            input_source="delegate",
        )
        try:
            run = await self._executor.run_level(child_request, child)
        except ApprovalNeededError as exc:
            self.pending_approval = exc.needed  # carries the chain; the root pauses
            raise
        except NodeExecutionError as exc:
            details = exc.details or {}
            code = str(details.get("error_code") or "AgentError")
            self._last_nested = _nested_record(level, delegate, details, error=(code, str(exc)))
            if code in _FATAL_CODES:
                raise _DelegateFatalError(exc, code) from exc
            return {"status": "error", "error_code": code, "result": str(exc)}
        self._last_nested = _nested_record(level, delegate, run.details or {}, result=run.output)
        encoded = json.dumps(run.output, default=str)
        if len(encoded.encode()) > MAX_RESULT_BYTES:
            return {
                "status": "succeeded",
                "truncated": True,
                "result": encoded.encode()[:MAX_RESULT_BYTES].decode(errors="ignore"),
            }
        return {"status": "succeeded", "result": run.output}

    async def audit(self, agent: str, record: ToolAuditRecord) -> None:
        nested, self._last_nested = self._last_nested, None
        if nested is not None and record.call.tool in self._delegates:
            self.nested[id(record)] = nested
        details = self._details.pop(record.call.tool, None) or {}
        info = self._chain_info(record.call.tool)
        if info is not None:
            details = {**details, "delegation": info}
        await self._runner.record(
            self._request(agent, record.call),
            record.outcome,
            reason=record.reason,
            details=details,
        )


def _delegation_failure(
    exc: Exception,
    snapshot: dict[str, Any],
    gateway: DelegatingGateway,
    budget: DelegationBudget | None,
) -> NodeExecutionError | None:
    """A failure that came from the shared caps or from a fatal delegate, if it is one."""
    cause = exc.__cause__
    if isinstance(cause, _DelegateFatalError):
        err = cause.error
        return _failure(
            err.error_type,
            str(err),
            cause.code,
            snapshot,
            exc,
            retryable=err.retryable,
            nested=gateway.nested,
            budget=budget,
        )
    if isinstance(cause, SharedToolCallCapError | AgentBudgetExceededError):
        return _failure(
            ErrorType.AGENT_FAILED,
            str(cause),
            cause.code,
            snapshot,
            exc,
            nested=gateway.nested,
            budget=budget,
        )
    return None


class AgentVersionExecutor:
    """The ``agent.run`` executor (``AgentVersionRunner``, ADR-019). The handler built around it
    resolves the node's References; this loads the Agent Version by id and runs it. A Delegation
    (ADR-025) runs the same code for the delegate, one level down, under the root's budget."""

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
        return await self.run_level(request, None)

    async def _tree_tools(
        self,
        organization_id: uuid.UUID,
        settings: AgentSettings,
        granted: set[str],
        seen: frozenset[uuid.UUID],
        remaining_depth: int,
    ) -> list[str]:
        """Effective Tools of every Agent a root could reach by Delegation (ADR-031: the chain is
        one Agent for the separation rule). Unloadable delegates are skipped: they cannot run."""
        if remaining_depth <= 0:
            return []
        found: list[str] = []
        for version_id in settings.delegates:
            record = await self._versions.load(organization_id, version_id)
            if record is None or record.archived or record.agent_id in seen:
                continue
            try:
                child = AgentSettings.model_validate(record.config)
            except ValidationError:
                continue
            found += effective_tools(child.allowed_tools, granted)
            found += await self._tree_tools(
                organization_id, child, granted, seen | {record.agent_id}, remaining_depth - 1
            )
        return found

    async def _delegates(
        self, organization_id: uuid.UUID, settings: AgentSettings
    ) -> dict[str, _Delegate]:
        delegates: dict[str, _Delegate] = {}
        for version_id in settings.delegates:
            record = await self._versions.load(organization_id, version_id)
            name = str(version_id)
            if record is not None:
                try:
                    name = AgentSettings.model_validate(record.config).name
                except ValidationError:
                    record = None
            tool = delegate_tool_name(name)
            delegates[tool] = _Delegate(tool, version_id, record, name)
        return delegates

    async def run_level(  # noqa: C901, PLR0912, PLR0915
        self, request: AgentRunRequest, level: _Level | None
    ) -> AgentRunResult:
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
                        t
                        for t in settings.allowed_tools
                        if not t.startswith(EVALUATOR_BLOCKED_PREFIX)
                    ],
                    "delegates": [],  # ADR-025: an Evaluator never delegates
                    "limits": settings.limits.model_copy(update={"delegation_depth": 0}),
                }
            )
        granted = await self._runner.permissions.granted_tools(request.organization_id)
        effective = effective_tools(settings.allowed_tools, granted)
        known = self._registry.names()
        separation = check_agent_tool_separation(  # ADR-031, checked again at run time
            [self._registry.get(name) for name in effective if name in known],
            settings.private_egress_override,
        )
        if not separation.allowed:
            raise NodeExecutionError(ErrorType.AGENT_FAILED, separation.reason or "tools mixed")
        limits = settings.limits
        force_egress = separation.force_egress_approval
        is_root = level is None
        if level is None:  # the root: its limits are the ceiling for the whole tree
            tree = await self._tree_tools(
                request.organization_id,
                settings,
                set(granted),
                frozenset({record.agent_id}),
                limits.delegation_depth,
            )
            whole = check_agent_tool_separation(  # ADR-025 + ADR-031: the chain is one Agent
                [self._registry.get(name) for name in [*effective, *tree] if name in known],
                settings.private_egress_override,
            )
            if not whole.allowed:
                raise NodeExecutionError(ErrorType.AGENT_FAILED, whole.reason or "tools mixed")
            # ADR-027: attempts and Evaluator calls of one Step share a pool (tool calls, time,
            # tokens); this root tree may spend only what is left of it
            pool = request.budget
            max_calls, token_budget, seconds = (
                limits.max_tool_calls,
                limits.token_budget,
                float(limits.timeout_seconds),
            )
            if pool is not None:
                pool.bind(limits)
                max_calls = min(max_calls, pool.remaining_tool_calls())
                seconds = min(seconds, pool.remaining_seconds())
                if limits.max_tokens is not None:
                    token_budget = min(token_budget, max(1, limits.max_tokens - pool.tokens))
            level = _Level(
                chain=(DelegationLevel(record.agent_id, record.id, settings.name),),
                budget=DelegationBudget(
                    max_tool_calls=max_calls,
                    token_budget=token_budget,
                    deadline=time.monotonic() + seconds,
                ),
                depth_limit=limits.delegation_depth,
                force_egress_approval=whole.force_egress_approval,
                autonomous=settings.execution_mode == "autonomous",
                root_node=request.node_id,
            )
            force_egress = whole.force_egress_approval
        else:
            force_egress = force_egress or level.force_egress_approval
            level = dataclasses.replace(
                level, autonomous=level.autonomous or settings.execution_mode == "autonomous"
            )
        mode = "autonomous" if level.autonomous else settings.execution_mode
        delegates = await self._delegates(request.organization_id, settings)
        snapshot = {
            "agent_version_id": str(record.id),
            "agent_id": str(record.agent_id),
            "agent_version": record.version,
            "settings_snapshot": _snapshot(
                settings, resolved.provider_name, resolved.model or settings.model, effective
            ),
        }
        gateway = DelegatingGateway(
            self._runner,
            ToolIdentity(
                organization_id=request.organization_id,
                actor="agent",
                execution_id=request.execution_id,
                node_id=request.node_id,
                agent_version_id=str(record.id),  # the audit names the exact Agent Version
                authorized_tools=frozenset(settings.allowed_tools),  # execution authorization
            ),
            mode=mode,
            connection_id=request.connection_id,
            approval_request_id=request.approval_request_id,
            force_egress_approval=force_egress,
            executor=self,
            level=level,
            delegates=delegates,
            request=request,
        )
        budget = level.budget
        # a delegate gets the smaller of its own limit and what the root has left
        max_tool_calls = min(limits.max_tool_calls, budget.remaining_tool_calls())
        timeout = min(float(limits.timeout_seconds), budget.remaining_seconds())
        if timeout <= 0:
            raise NodeExecutionError(
                ErrorType.AGENT_FAILED,
                "no time left in the root Step",
                details={**snapshot, "error_code": "AgentTimeout"},
            )
        prompt = settings.system_prompt
        if delegates:
            prompt += (
                '\n\nDelegate tools (agent.<name>) take {"task": string, "context"?: object} '
                'and return {"status", "result"}.'
            )
        agent = Agent(
            config=AgentConfig(
                name=request.node_id,
                system_prompt=prompt,
                task_prompt=request.task or DEFAULT_TASK,
                # per call, the runner checks live Grants; the Delegation Tools are the ones this
                # Agent Version lists in ``delegates``
                allowed_tools=[*settings.allowed_tools, *delegates],
                # a tool call is one iteration; one more for the final answer, one so that the
                # tool-call cap (a typed error of its own) is what stops a looping Agent
                max_iterations=max_tool_calls + 2,
                timeout_seconds=timeout,
                tool_timeout_seconds=timeout,  # the Tool's own timeout rules
                model=resolved.model or settings.model,
                temperature=settings.temperature,
                max_tool_calls=max_tool_calls,
                max_retries=limits.max_retries,
                input_source=request.input_source,
            ),
            provider=_MeteredProvider(resolved.provider, budget),
            gateway=gateway,
            input_schema=_AgentInput,
            output_schema=request.output_model or _AgentOutput,
        )
        rolled = budget if is_root else None
        chain_names = [lv.name for lv in level.chain]

        def fail(
            error_type: ErrorType,
            exc: Exception,
            code: str,
            *,
            retryable: bool = False,
            message: str | None = None,
        ) -> NodeExecutionError:
            return _failure(
                error_type,
                message if message is not None else str(exc),
                code,
                snapshot,
                exc,
                retryable=retryable,
                nested=gateway.nested,
                budget=rolled,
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
                needed = gateway.pending_approval
                if level.depth > 0 and not needed.delegation_chain:  # set where it arose
                    needed = needed.model_copy(update={"delegation_chain": chain_names})
                if level.depth == 0:
                    needed = needed.model_copy(update={"context": request.upstream})
                raise ApprovalNeededError(needed) from exc
            special = _delegation_failure(exc, snapshot, gateway, rolled)
            if special is not None:
                raise special from exc
            cause = exc.__cause__
            if isinstance(cause, ToolError) and cause.outcome == "denied":
                raise fail(ErrorType.TOOL_DENIED, exc, "ToolDenied", message=str(cause)) from exc
            raise fail(ErrorType.AGENT_FAILED, exc, "AgentToolError") from exc
        except AgentToolPermissionError as exc:
            raise fail(ErrorType.TOOL_DENIED, exc, "ToolDenied") from exc
        except AgentMaxToolCallsError as exc:
            raise fail(ErrorType.AGENT_FAILED, exc, "AgentMaxToolCalls") from exc
        except AgentTimeoutError as exc:
            raise fail(ErrorType.AGENT_FAILED, exc, "AgentTimeout", retryable=True) from exc
        except AgentProviderError as exc:
            raise fail(ErrorType.AGENT_FAILED, exc, "AgentProviderError", retryable=True) from exc
        except AgentInvalidOutputError as exc:
            # the message never carries the raw model output
            raise fail(ErrorType.AGENT_FAILED, exc, "AgentInvalidOutput") from exc
        except AgentMaxIterationsError as exc:
            raise fail(ErrorType.AGENT_FAILED, exc, "AgentMaxIterations") from exc
        except AgentInternalError as exc:
            special = _delegation_failure(exc, snapshot, gateway, rolled)
            if special is not None:
                raise special from exc
            raise fail(ErrorType.AGENT_FAILED, exc, "AgentError") from exc
        except (AgentError, LLMError) as exc:
            raise fail(ErrorType.AGENT_FAILED, exc, "AgentError") from exc
        usage = _usage_details(result.usage)
        if rolled is not None:  # child usage rolls up into the root Step and the organization
            usage = _rolled_usage(usage, rolled)
        return AgentRunResult(
            output=result.output.model_dump(),
            details={
                **snapshot,
                **usage,
                "model": resolved.model or settings.model,
                "tool_calls": _tool_call_details(result.tool_calls, gateway.nested),
            },
        )


def _rolled_usage(usage: dict[str, Any], budget: DelegationBudget) -> dict[str, Any]:
    """The root's usage with every level added (the budget meters every LLM call of the tree)."""
    return {
        **usage,
        "llm_calls": budget.llm_calls,
        "prompt_tokens": budget.prompt_tokens,
        "completion_tokens": budget.completion_tokens,
        "estimated_cost_usd": None if budget.cost is None else str(budget.cost),
    }


def _failure(
    error_type: ErrorType,
    message: str,
    code: str,
    snapshot: dict[str, Any],
    exc: Exception,
    *,
    retryable: bool = False,
    nested: dict[int, dict[str, Any]] | None = None,
    budget: DelegationBudget | None = None,
) -> NodeExecutionError:
    state = getattr(exc, "state", None)
    calls = _tool_call_details(state.tool_calls, nested) if state is not None else []
    usage = _failed_usage(exc) or {}
    if budget is not None and budget.llm_calls:
        usage = _rolled_usage(usage, budget)
    details = {**snapshot, "error_code": code, "tool_calls": calls, **usage}
    return NodeExecutionError(error_type, message, retryable=retryable, details=details)
