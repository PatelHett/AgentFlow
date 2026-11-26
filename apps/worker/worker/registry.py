"""Pluggable node handlers keyed by node type.

ADR-012/013 add tool-backed handlers (for example an email fetch) by calling ``register``; the
workflow and the generic ``execute_node`` activity never change. A node type without a handler
fails the execution with ``UnsupportedNodeType`` instead of being skipped.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from pydantic import BaseModel, ConfigDict

from agentflow_agents import (
    Agent,
    AgentConfig,
    AgentError,
    AgentProviderError,
    AgentTimeoutError,
    AgentUsage,
    ToolAuditRecord,
    ToolCall,
    ToolDecision,
)
from agentflow_execution import ErrorType
from agentflow_llm import (
    FactoryProviderResolver,
    LLMError,
    LLMProvider,
    LLMProviderResolver,
    RequestedProvider,
)
from agentflow_tools import (
    ApprovalGrant,
    ToolError,
    ToolIdentity,
    ToolRequest,
    ToolRunner,
    approval_arguments,
)
from worker.agent_versions import AgentVersionLoader
from worker.approvals import ApprovalNeeded, ApprovalNeededError
from worker.errors import NodeExecutionError
from worker.expressions import ExpressionError, evaluate
from worker.messages import JoinStatus
from worker.plan import PlanNode
from worker.references import _MISSING, ReferenceScope, resolve_argument

if TYPE_CHECKING:
    from worker.evaluation import StepBudget


class StepCheckpoints(Protocol):
    """Where an ``agent.run`` Step with an Evaluator (ADR-027) records each attempt as it ends, and
    reads what an earlier delivery of the same Step already recorded (a crash or retry never
    repeats a recorded attempt)."""

    async def load(self) -> list[dict[str, Any]]: ...

    async def save(self, evaluation: dict[str, Any]) -> None: ...


@dataclass(frozen=True)
class NodeContext:
    organization_id: uuid.UUID
    execution_id: uuid.UUID
    node: PlanNode
    trigger_input: dict[str, Any]
    upstream: dict[str, dict[str, Any]]  # output of each live predecessor, by node id
    attempt: int
    trace_id: str | None = None  # correlates this step with the API request and LLM calls
    approval_request_id: uuid.UUID | None = None  # the approved request, when re-run after one
    # ADR-019: outputs of the nodes this node reads by reference (any upstream node, not only the
    # live predecessors), and the current For-Each element (ADR-024) when inside a body.
    referenced: dict[str, dict[str, Any]] = field(default_factory=dict)
    item: Any = _MISSING
    item_index: int | None = None  # ADR-024: position of ``item`` in the For-Each list
    join: JoinStatus | None = None  # ADR-024: the outcome of the paths into a Join node
    checkpoints: StepCheckpoints | None = None  # ADR-027: the Step's attempt record

    @property
    def variables(self) -> dict[str, Any]:
        """Names visible to expressions. The shared roots (ADR-019) are ``nodes``, ``payload``
        (the trigger output) and, inside a For-Each body, ``item``; ``input``, ``upstream`` and
        the flattened outputs stay for workflow versions written before them."""
        shared: dict[str, Any] = {
            "nodes": {node_id: {"output": out} for node_id, out in self.referenced.items()},
            "payload": self.trigger_input,
        }
        if self.item is not _MISSING:
            shared["item"] = self.item
            shared["item_index"] = self.item_index
        return {**self.flattened, **shared, "input": self.trigger_input, "upstream": self.upstream}

    @property
    def scope(self) -> ReferenceScope:
        return ReferenceScope(
            trigger_input=self.trigger_input,
            nodes=self.referenced,
            port_types=self.node.port_types,
            item=self.item,
        )

    @property
    def flattened(self) -> dict[str, Any]:
        flat: dict[str, Any] = {}
        for node_id in sorted(self.upstream):
            flat.update(self.upstream[node_id])
        return flat


@dataclass(frozen=True)
class NodeResult:
    output: dict[str, Any]
    branch: str | None = None  # the edge handle a condition selected ("true"/"false")
    details: dict[str, Any] | None = None


NodeHandler = Callable[[NodeContext], Awaitable[NodeResult]]
ELSE_HANDLE = "else"


@dataclass
class NodeRegistry:
    _handlers: dict[str, NodeHandler] = field(default_factory=dict)
    # ADR-020: where plan validation looks up the Agent Versions that ``agent.run`` nodes name
    agent_versions: AgentVersionLoader | None = None

    def register(self, node_type: str, handler: NodeHandler) -> None:
        self._handlers[node_type] = handler

    def supports(self, node_type: str) -> bool:
        return node_type in self._handlers

    def handler(self, node_type: str) -> NodeHandler:
        try:
            return self._handlers[node_type]
        except KeyError:
            raise NodeExecutionError(
                ErrorType.UNSUPPORTED_NODE_TYPE,
                f"node type {node_type!r} is not supported by this worker",
            ) from None

    def unsupported(self, node_types: list[str]) -> list[str]:
        return sorted({t for t in node_types if t not in self._handlers})


# --- built-in handlers -------------------------------------------------------------------------


def _expression(ctx: NodeContext) -> str:
    expression = ctx.node.config.get("expression")
    if not isinstance(expression, str):
        raise NodeExecutionError(
            ErrorType.EXPRESSION_ERROR, f"node {ctx.node.id!r} has no expression"
        )
    return expression


async def trigger_handler(ctx: NodeContext) -> NodeResult:
    return NodeResult(output=dict(ctx.trigger_input))


async def webhook_trigger_handler(ctx: NodeContext) -> NodeResult:
    """ADR-028: the verified request body is the ``payload`` output, labelled Untrusted Content
    (ADR-031) so everything downstream treats it as data, never as instructions."""
    return NodeResult(
        output={
            "payload": dict(ctx.trigger_input),
            "content_trust": "untrusted",
            "content_source": "webhook",  # the ADR-031 label an Agent prompt block carries
        }
    )


async def transform_handler(ctx: NodeContext) -> NodeResult:
    try:
        value = evaluate(_expression(ctx), ctx.variables)
    except ExpressionError as exc:
        raise NodeExecutionError(ErrorType.EXPRESSION_ERROR, str(exc)) from exc
    return NodeResult(output=value if isinstance(value, dict) else {"value": value})


def _truth(case: str, expression: str, ctx: NodeContext) -> bool:
    """A Branch condition must be a boolean: there is no truthiness coercion (ADR-024)."""
    try:
        value = evaluate(expression, ctx.variables)
    except ExpressionError as exc:
        raise NodeExecutionError(ErrorType.EXPRESSION_ERROR, str(exc)) from exc
    if not isinstance(value, bool):
        raise NodeExecutionError(
            ErrorType.BRANCH_RESULT_NOT_BOOLEAN,
            f"Branch {ctx.node.id!r} case {case!r}: expression {expression!r} returned "
            f"{type(value).__name__}, not a boolean",
        )
    return value


async def branch_handler(ctx: NodeContext) -> NodeResult:
    """ADR-024: ordered ``cases`` top to bottom, the first true one is chosen, else ``else``. The
    two-way form (``expression``) maps onto the cases ``true`` and ``else`` (handle ``false``)."""
    cases = ctx.node.config.get("cases")
    if isinstance(cases, list):
        chosen = ELSE_HANDLE
        for case in cases:
            if _truth(str(case["name"]), str(case["expression"]), ctx):
                chosen = str(case["name"])
                break
        # A condition forwards its input data so the selected branch can keep working with it.
        return NodeResult(output={**ctx.flattened, "case": chosen}, branch=chosen)
    matched = _truth("true", _expression(ctx), ctx)
    return NodeResult(
        output={**ctx.flattened, "matched": matched}, branch="true" if matched else "false"
    )


async def join_handler(ctx: NodeContext) -> NodeResult:
    """``control.join`` (ADR-024): the output is keyed by incoming node id; skipped or failed
    paths are ``null`` and listed in ``status``."""
    status = ctx.join
    if status is None:
        raise NodeExecutionError(ErrorType.ACTIVITY_FAILED, "a Join ran without path outcomes")
    if status.fail:
        detail = "; ".join(f"{node}: {message}" for node, message in sorted(status.errors.items()))
        raise NodeExecutionError(
            ErrorType.JOIN_FAILED, f"every path into Join {ctx.node.id!r} failed ({detail})"
        )
    output: dict[str, Any] = {node: ctx.upstream.get(node) for node in sorted(ctx.upstream)}
    for node in [*status.skipped, *status.failed]:
        output[node] = None
    output["status"] = {
        "completed": sorted(status.completed),
        "skipped": sorted(status.skipped),
        "failed": sorted(status.failed),
    }
    inputs = [
        {"node_id": node, "status": label}
        for label, group in (
            ("completed", status.completed),
            ("skipped", status.skipped),
            ("failed", status.failed),
        )
        for node in sorted(group)
    ]
    return NodeResult(output=output, details={"join": {"policy": status.policy, "inputs": inputs}})


async def for_each_placeholder(ctx: NodeContext) -> NodeResult:
    raise NodeExecutionError(
        ErrorType.ACTIVITY_FAILED, "a For-Each is run by the interpreter, not by a handler"
    )


async def approval_handler(ctx: NodeContext) -> NodeResult:
    """``approval.human``: a gate. The first run asks for approval (the workflow pauses); the
    run after an approval lets the data through, so everything downstream is the guarded
    operation. A rejection or expiry never reaches this handler again."""
    if ctx.approval_request_id is None:
        raise ApprovalNeededError(
            ApprovalNeeded(
                kind="gate", prompt=str(ctx.node.config.get("prompt")), context=ctx.upstream
            )
        )
    return NodeResult(
        output={
            **ctx.flattened,
            "approval": {"request_id": str(ctx.approval_request_id), "decision": "approved"},
        },
        details={"approval_request_id": str(ctx.approval_request_id)},
    )


class _AgentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input: dict[str, Any]
    upstream: dict[str, Any]


class _AgentOutput(BaseModel):
    model_config = ConfigDict(extra="allow")


class _NoToolsGateway:
    """Agents get no tools until the tool registry exists (ADR-012): everything is denied."""

    async def authorize(self, agent: str, call: ToolCall) -> ToolDecision:
        return ToolDecision(allowed=False, reason="no tools are available to agents yet")

    async def invoke(self, agent: str, call: ToolCall) -> dict[str, Any]:
        raise PermissionError("no tools are available to agents yet")

    async def audit(self, agent: str, record: ToolAuditRecord) -> None:
        return None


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


def _failed_usage(exc: Exception) -> dict[str, Any] | None:
    """The usage a failed agent run had accumulated (the runtime snapshots it into the error)."""
    state = exc.state if isinstance(exc, AgentError) else None
    return _usage_details(state.usage) if state is not None and state.usage.llm_calls else None


def make_agent_handler(
    provider_factory: Callable[[], LLMProvider], resolver: LLMProviderResolver | None = None
) -> NodeHandler:
    """LLM reasoning (LangGraph via ``agentflow_agents``) runs only inside this handler, which
    only ever runs inside a Temporal activity. Tools arrive with ADR-012: until then the agent
    has none, so the gateway denies everything."""

    async def agent_handler(ctx: NodeContext) -> NodeResult:
        prompt = ctx.node.config.get("prompt")
        model = ctx.node.config.get("model")
        provider_name = ctx.node.config.get("provider")
        resolved_details: dict[str, Any] = {}
        if resolver is None:
            provider = provider_factory()
        else:  # Agent config, then organization default, then environment
            resolved = resolver.resolve_llm_provider(
                ctx.organization_id,
                RequestedProvider(
                    provider=provider_name if isinstance(provider_name, str) else None,
                    model=model if isinstance(model, str) else None,
                ),
            )
            provider = resolved.provider
            resolved_details = {"llm_provider": resolved.provider_name, "llm_model": resolved.model}
        agent = Agent(
            config=AgentConfig(
                name=ctx.node.id,
                system_prompt="You are one step of an automated workflow. Follow the task exactly.",
                task_prompt=str(prompt),
                allowed_tools=[],
                model=model if isinstance(model, str) else None,
            ),
            provider=provider,
            gateway=_NoToolsGateway(),
            input_schema=_AgentInput,
            output_schema=_AgentOutput,
        )
        try:
            result = await agent.run(
                {"input": ctx.trigger_input, "upstream": ctx.upstream}, trace_id=ctx.trace_id
            )
        except (AgentProviderError, AgentTimeoutError) as exc:
            raise NodeExecutionError(
                ErrorType.AGENT_FAILED, str(exc), retryable=True, details=_failed_usage(exc)
            ) from exc
        except (AgentError, LLMError) as exc:
            raise NodeExecutionError(
                ErrorType.AGENT_FAILED, str(exc), details=_failed_usage(exc)
            ) from exc
        details = {**_usage_details(result.usage), **resolved_details}
        if isinstance(model, str):
            details["model"] = model
        return NodeResult(output=result.output.model_dump(), details=details)

    return agent_handler


def _resolve_arguments(arguments: dict[str, Any], ctx: NodeContext) -> dict[str, Any]:
    """Literal values pass through; ``{"expr": "..."}`` is evaluated against the upstream data
    with the same whitelisted evaluator as transform nodes (no code execution); References
    (``{{ nodes.<id>.output.<port> }}``, ``{{ payload.<field> }}``) are pure path lookups."""
    resolved: dict[str, Any] = {}
    for name, value in arguments.items():
        if isinstance(value, dict) and set(value) == {"expr"} and isinstance(value["expr"], str):
            try:
                resolved[name] = evaluate(value["expr"], ctx.variables)
            except ExpressionError as exc:
                raise NodeExecutionError(
                    ErrorType.EXPRESSION_ERROR, f"argument {name!r}: {exc}"
                ) from exc
        else:
            resolved[name] = resolve_argument(name, value, ctx.scope)
    return resolved


def make_tool_handler(runner: ToolRunner) -> NodeHandler:
    """``action.tool``: runs one registered tool through the registry for the execution's
    organization. The tool name comes from the validated workflow version; the registry still
    checks the organization grant, the execution authorization, the input schema, approvals and
    the connection's organization on every call, and writes the audit record."""

    async def tool_handler(ctx: NodeContext) -> NodeResult:
        config = ctx.node.config
        tool, connection_id = config.get("tool"), config.get("connection_id")
        if not isinstance(tool, str):
            raise NodeExecutionError(ErrorType.TOOL_FAILED, f"node {ctx.node.id!r} names no tool")
        raw_arguments = config.get("arguments")
        arguments = _resolve_arguments(
            raw_arguments if isinstance(raw_arguments, dict) else {}, ctx
        )
        request = ToolRequest(
            tool=tool,
            arguments=arguments,
            identity=ToolIdentity(
                organization_id=ctx.organization_id,
                actor="system",
                execution_id=ctx.execution_id,
                node_id=ctx.node.id,
                authorized_tools=frozenset({tool}),  # execution-level authorization
            ),
            connection_id=connection_id if isinstance(connection_id, str) else None,
            # stable across Temporal retries: an idempotent tool never repeats its side effect
            idempotency_key=f"{ctx.execution_id}:{ctx.node.id}",
            # the approved request of this very call (ADR-014); the verifier checks the binding
            approval=(
                ApprovalGrant(token=str(ctx.approval_request_id))
                if ctx.approval_request_id is not None
                else None
            ),
        )
        try:
            if ctx.approval_request_id is None and await runner.needs_approval(request):
                # the approver sees the complete arguments (secrets redacted); too large -> error
                view = approval_arguments(tool, arguments)
                raise ApprovalNeededError(
                    ApprovalNeeded(
                        kind="tool_call",
                        tool=tool,
                        arguments=view.shown,
                        arguments_digest=view.digest,
                        arguments_size_bytes=view.size_bytes,
                        context=ctx.upstream,
                    )
                )
            run = await runner.run_metered(request)
        except ToolError as exc:
            kind = ErrorType.TOOL_DENIED if exc.outcome == "denied" else ErrorType.TOOL_FAILED
            raise NodeExecutionError(kind, str(exc), retryable=exc.retryable) from exc
        details: dict[str, Any] = {"tool": tool}
        usage = run.usage
        if usage.llm_calls:  # a tool that calls a model reports it like an agent step does
            details |= {
                "llm_calls": usage.llm_calls,
                "prompt_tokens": usage.prompt_tokens,
                "completion_tokens": usage.completion_tokens,
                "estimated_cost_usd": (
                    None if usage.estimated_cost_usd is None else str(usage.estimated_cost_usd)
                ),
                "llm_correlation_ids": usage.correlation_ids,
            }
        return NodeResult(output=run.output, details=details)

    return tool_handler


async def output_handler(ctx: NodeContext) -> NodeResult:
    """``output`` (ADR-019): its input is the Execution result. The interpreter reads this
    node's output as the result; with several incoming edges the live outputs are merged."""
    return NodeResult(output=ctx.flattened)


class AgentVersionUnavailableError(Exception):
    """The Agent Version named by an ``agent.run`` node is archived or removed (ADR-020)."""


@dataclass(frozen=True)
class AgentRunRequest:
    """What the Agent Version executor (ADR-020) is asked to run. It is addressed by the immutable
    Agent Version id only: the live Agent is never consulted."""

    organization_id: uuid.UUID
    execution_id: uuid.UUID
    node_id: str
    agent_version_id: str
    inputs: dict[str, Any]
    evaluator: dict[str, Any] | None = None  # ADR-027
    trace_id: str | None = None
    # what the executor needs beyond the resolved inputs (ADR-020)
    trigger_input: dict[str, Any] = field(default_factory=dict)
    upstream: dict[str, dict[str, Any]] = field(default_factory=dict)
    task: str | None = None
    connection_id: str | None = None
    approval_request_id: uuid.UUID | None = None
    input_source: str = "tool_output"  # ADR-031 label of the run input ("webhook" for a webhook)
    # ADR-027: set by the attempt loop for the runs it makes; never by the handler
    role: str = (
        "agent"  # "evaluator": non-sensitive Tools only, Autonomous, no delegation, no memory
    )
    budget: "StepBudget | None" = None  # the Step's shared token / tool-call / time pool
    output_model: type[BaseModel] | None = None  # what the final output must validate against
    checkpoints: StepCheckpoints | None = None


@dataclass(frozen=True)
class AgentRunResult:
    output: dict[str, Any]
    details: dict[str, Any] | None = None  # usage and the settings snapshot (ADR-016, ADR-020)


class AgentVersionRunner(Protocol):
    """The extension point ADR-020 implements. It raises ``AgentVersionUnavailableError`` before
    any model call when the version cannot be run, and may raise ``NodeExecutionError``."""

    async def run(self, request: AgentRunRequest) -> AgentRunResult: ...


def _input_source(ctx: NodeContext) -> str:
    """The ADR-031 label of the data an Agent receives: ``webhook`` when a verified webhook request
    started the Execution (its trigger output carries ``content_source``), else ``tool_output``."""
    outputs = [*ctx.upstream.values(), *ctx.referenced.values()]
    return (
        "webhook" if any(o.get("content_source") == "webhook" for o in outputs) else "tool_output"
    )


def make_agent_run_handler(runner: AgentVersionRunner) -> NodeHandler:
    """``agent.run``: resolve the References in ``inputs``, then hand the Agent Version id and
    the resolved inputs to the runner. Nothing here reads a prompt, a tool list or a model."""

    async def agent_run_handler(ctx: NodeContext) -> NodeResult:
        config = ctx.node.config
        version_id = config.get("agent_version_id")
        if not isinstance(version_id, str):
            raise NodeExecutionError(
                ErrorType.AGENT_VERSION_UNAVAILABLE, f"node {ctx.node.id!r} names no Agent Version"
            )
        raw_inputs = config.get("inputs")
        inputs = {
            name: resolve_argument(name, value, ctx.scope)
            for name, value in (raw_inputs if isinstance(raw_inputs, dict) else {}).items()
        }
        evaluator = config.get("evaluator")
        task, connection_id = config.get("task"), config.get("connection_id")
        try:
            result = await runner.run(
                AgentRunRequest(
                    organization_id=ctx.organization_id,
                    execution_id=ctx.execution_id,
                    node_id=ctx.node.id,
                    agent_version_id=version_id,
                    inputs=inputs,
                    evaluator=evaluator if isinstance(evaluator, dict) else None,
                    trace_id=ctx.trace_id,
                    trigger_input=ctx.trigger_input,
                    upstream=ctx.upstream,
                    task=task if isinstance(task, str) and task else None,
                    connection_id=connection_id if isinstance(connection_id, str) else None,
                    approval_request_id=ctx.approval_request_id,
                    input_source=_input_source(ctx),
                    checkpoints=ctx.checkpoints,
                )
            )
        except AgentVersionUnavailableError:
            raise NodeExecutionError(
                ErrorType.AGENT_VERSION_UNAVAILABLE, f"Agent Version {version_id!r} is unavailable"
            ) from None
        return NodeResult(
            output=result.output, details={**(result.details or {}), "agent_version_id": version_id}
        )

    return agent_run_handler


def default_registry(
    provider_factory: Callable[[], LLMProvider],
    tools: ToolRunner | None = None,
    agent_versions: AgentVersionLoader | None = None,
    resolver: LLMProviderResolver | None = None,
) -> NodeRegistry:
    registry = NodeRegistry(agent_versions=agent_versions)
    registry.register("trigger.manual", trigger_handler)
    registry.register("trigger.schedule", trigger_handler)
    registry.register("trigger.webhook", webhook_trigger_handler)
    registry.register("action.transform", transform_handler)
    registry.register("condition.branch", branch_handler)
    registry.register("agent.llm", make_agent_handler(provider_factory, resolver))
    registry.register("approval.human", approval_handler)
    registry.register("output", output_handler)
    registry.register("control.join", join_handler)
    registry.register("control.for_each", for_each_placeholder)
    if tools is not None:
        registry.register("action.tool", make_tool_handler(tools))
    if tools is not None and agent_versions is not None:
        # ADR-020's executor behind ADR-019's handler (References resolved here, the Agent Version
        # by id there); imported here because the executor builds on this module's types
        from worker.agent_run import AgentVersionExecutor

        executor = AgentVersionExecutor(
            agent_versions, resolver or FactoryProviderResolver(provider_factory), tools
        )
        registry.register("agent.run", make_agent_run_handler(executor))
    return registry
