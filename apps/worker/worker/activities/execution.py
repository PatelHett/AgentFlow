"""Activities: the only place the worker touches Postgres, the LLM or any other outside world.

Every activity is idempotent (safe on retry and duplicate delivery). Blocking store calls run in
a thread so the activity event loop stays responsive.
"""

import asyncio
import logging
import time
import uuid
from collections.abc import Mapping
from datetime import timedelta
from typing import Any

from temporalio import activity
from temporalio.exceptions import ApplicationError

from agentflow_execution import MAX_PAYLOAD_BYTES, ErrorType, payload_size
from agentflow_execution.json_logging import bind_trace_id, reset_trace_id
from agentflow_tools import ToolRunner
from agentflow_tools.validation import agent_version_info, tool_infos
from worker.approvals import (
    ApprovalNeededError,
    ApprovalSettlement,
    ApprovalTicket,
    RequestApprovalInput,
    SettleApprovalInput,
)
from worker.errors import ExecutionNotFoundError, NodeExecutionError, TransientError
from worker.evaluation import StoreStepCheckpoints
from worker.messages import (
    BeginInput,
    CloseStepsInput,
    FinishInput,
    ForEachFinishInput,
    ForEachStarted,
    ForEachStartInput,
    IterationInfo,
    NodeOutcome,
    NodeRunInput,
    PlanInput,
    ReconcileInput,
    ReconcileResult,
    SkippedInput,
    StatusOutput,
)
from worker.plan import ExecutionPlan, build_plan
from worker.reconcile import reconcile_open_executions
from worker.references import _MISSING, ReferenceScope, resolve_argument
from worker.registry import NodeContext, NodeRegistry
from worker.store import StepStatus, WorkerStore
from workflow_validation import (
    AgentVersionInfo,
    IntegrationConnection,
    ValidationContext,
    agent_version_ids,
    validate,
)

node_log = logging.getLogger("agentflow.worker.node")

BEGIN = "begin_execution"
LOAD_PLAN = "load_plan"
EXECUTE_NODE = "execute_node"
FINISH = "finish_execution"
CLOSE_STEPS = "close_open_steps"
RECORD_SKIPPED = "record_skipped_steps"
REQUEST_APPROVAL = "request_approval"
SETTLE_APPROVAL = "settle_approval"
RECONCILE = "reconcile_executions"
START_FOR_EACH = "start_for_each"
FINISH_FOR_EACH = "finish_for_each"
MAX_ITEM_BYTES = 256 * 1024  # ADR-024: one For-Each element handed to an activity
DEFAULT_APPROVAL_TTL_SECONDS = 24 * 3600


def _error(error_type: ErrorType, message: str) -> dict[str, Any]:
    return {"type": error_type.value, "message": message}


def _structure(iteration: IterationInfo | None) -> dict[str, Any]:
    """The Step ``details`` that place a body Step inside its For-Each (ADR-024)."""
    if iteration is None:
        return {}
    return {
        "parent_step_id": str(iteration.parent_step_id) if iteration.parent_step_id else None,
        "iteration_index": iteration.index,
        "iteration_total": iteration.total,
    }


class ExecutionActivities:
    def __init__(
        self,
        store: WorkerStore,
        registry: NodeRegistry,
        tools: ToolRunner | None = None,
        approval_ttl_seconds: int = DEFAULT_APPROVAL_TTL_SECONDS,
    ) -> None:
        self._store = store
        self._registry = registry
        self._tools = tools
        self._approval_ttl = approval_ttl_seconds

    def all(self) -> list[Any]:
        return [
            self.begin_execution,
            self.load_plan,
            self.execute_node,
            self.finish_execution,
            self.close_open_steps,
            self.record_skipped_steps,
            self.start_for_each,
            self.finish_for_each,
            self.request_approval,
            self.settle_approval,
            self.reconcile_executions,
        ]

    @activity.defn(name=BEGIN)
    async def begin_execution(self, data: BeginInput) -> StatusOutput:
        try:
            status = await asyncio.to_thread(
                self._store.mark_running,
                data.ref.organization_id,
                data.ref.execution_id,
                data.run_id,
            )
        except ExecutionNotFoundError as exc:
            raise ApplicationError(
                str(exc), type=ErrorType.EXECUTION_NOT_FOUND.value, non_retryable=True
            ) from exc
        return StatusOutput(status=status)

    @activity.defn(name=LOAD_PLAN)
    async def load_plan(self, data: PlanInput) -> ExecutionPlan:
        """Load the exact version, re-validate it and refuse it unless it can run here."""
        request = data.request
        version = await asyncio.to_thread(
            self._store.load_version,
            request.organization_id,
            request.workflow_id,
            request.workflow_version_id,
            request.execution_id,
        )
        if version is None:
            raise ApplicationError(
                "workflow version not found",
                type=ErrorType.WORKFLOW_INVALID.value,
                non_retryable=True,
            )
        report = validate(
            version.definition,
            await self._validation_context(
                request.organization_id, version.connections, version.definition
            ),
        )
        if not report.valid:
            codes = sorted(
                {issue.code.value for issue in report.issues if issue.severity.value == "error"}
            )
            raise ApplicationError(
                f"workflow version failed validation: {', '.join(codes)}",
                type=ErrorType.WORKFLOW_INVALID.value,
                non_retryable=True,
            )
        plan = build_plan(version.definition, request.trigger_type)
        unsupported = self._registry.unsupported([n.type for n in plan.nodes])
        if unsupported:
            raise ApplicationError(
                f"unsupported node types: {', '.join(unsupported)}",
                type=ErrorType.UNSUPPORTED_NODE_TYPE.value,
                non_retryable=True,
            )
        return plan

    async def _validation_context(
        self,
        organization_id: uuid.UUID,
        connections: tuple[IntegrationConnection, ...],
        definition: Mapping[str, Any],
    ) -> ValidationContext:
        """Connections plus, when this worker runs tools, the registered tools and the grants of
        the execution's organization (a workflow using a tool the organization has not enabled is
        refused before anything runs), plus the Agent Versions of the organization that the
        ``agent.run`` nodes name (ADR-019/020)."""
        agent_versions = await self._agent_versions(organization_id, definition)
        if self._tools is None:
            return ValidationContext(connections=connections, agent_versions=agent_versions)
        granted = await self._tools.permissions.granted_tools(organization_id)
        return ValidationContext(
            connections=connections,
            tools=tool_infos(self._tools.registry, granted),
            agent_versions=agent_versions,
        )

    async def _agent_versions(
        self, organization_id: uuid.UUID, definition: Mapping[str, Any]
    ) -> tuple[AgentVersionInfo, ...] | None:
        loader = self._registry.agent_versions
        if loader is None:
            return None  # this worker cannot look them up: the existence rules are skipped
        found: list[AgentVersionInfo] = []
        for raw in agent_version_ids(definition):
            try:
                version_id = uuid.UUID(raw)
            except ValueError:
                continue  # reported as unknown
            record = await loader.load(organization_id, version_id)  # same organization
            if record is not None:
                found.append(
                    AgentVersionInfo(id=raw)
                    if self._tools is None
                    else agent_version_info(  # ADR-027: the Evaluator rules read the config
                        raw, record.config, self._tools.registry, agent_id=str(record.agent_id)
                    )
                )
        return tuple(found)

    @activity.defn(name=EXECUTE_NODE)
    async def execute_node(self, data: NodeRunInput) -> NodeOutcome:
        token = bind_trace_id(data.ref.trace_id)  # every log line of this activity carries it
        try:
            return await self._execute_node(data)
        finally:
            reset_trace_id(token)

    async def _execute_node(self, data: NodeRunInput) -> NodeOutcome:
        org, execution_id, node = data.ref.organization_id, data.ref.execution_id, data.node
        key = data.step_key or node.id  # a body Step is `<for_each>[<i>]/<node>` (ADR-024)
        attempt = activity.info().attempt
        stored = await asyncio.to_thread(self._store.completed_step, org, execution_id, key)
        if stored is not None:  # result of an earlier delivery was lost: do not run it again
            branch = (stored.details or {}).get("branch")
            return NodeOutcome(output=stored.output, branch=branch)
        if attempt > 1:
            # An earlier attempt that never reported back (timeout, killed worker) is over.
            abandoned = _error(ErrorType.ATTEMPT_ABANDONED, "attempt ended without a result")
            await asyncio.to_thread(
                self._store.close_open_steps,
                org,
                execution_id,
                key,
                StepStatus.FAILED,
                abandoned,
            )
        item: Any = _MISSING
        upstream = data.upstream
        structure = _structure(data.iteration)
        if data.item_ref is not None:
            item = await asyncio.to_thread(
                self._store.load_item,
                org,
                execution_id,
                data.item_ref.step_key,
                data.item_ref.index,
            )
            if data.iteration is not None and data.iteration.is_entry:
                # the body entry receives the element as its upstream data (read from the store)
                upstream = {
                    data.iteration.for_each_id: {
                        "item": item,
                        "item_index": data.iteration.index,
                    }
                }
        step_input = {"input": data.trigger_input, "upstream": upstream}
        await asyncio.to_thread(
            self._store.begin_step, org, execution_id, key, attempt, step_input, structure or None
        )
        fields = {
            "execution_id": str(execution_id),
            "node_id": node.id,
            "node_type": node.type,
            "attempt": attempt,
        }
        started = time.perf_counter()
        node_log.info("node started", extra={"fields": fields})
        context = NodeContext(
            organization_id=org,
            execution_id=execution_id,
            node=node,
            trigger_input=data.trigger_input,
            upstream=upstream,
            referenced=data.referenced,
            attempt=attempt,
            trace_id=data.ref.trace_id,
            approval_request_id=data.approval_request_id,
            item=item,
            item_index=data.item_ref.index if data.item_ref is not None else None,
            join=data.join,
            # ADR-027: an agent.run Step with an Evaluator checkpoints each attempt in its row
            checkpoints=(
                StoreStepCheckpoints(self._store, org, execution_id, key, attempt)
                if node.type == "agent.run"
                else None
            ),
        )
        try:
            result = await self._registry.handler(node.type)(context)
        except ApprovalNeededError as paused:
            node_log.info("node waiting for approval", extra={"fields": fields})
            # Not a failure: the step waits for a person; the workflow takes it from here.
            await asyncio.to_thread(self._store.wait_step, org, execution_id, key, attempt)
            return NodeOutcome(output={}, approval=paused.needed)
        except NodeExecutionError as failure:
            node_log.warning(
                "node failed",
                extra={"fields": {**fields, "error_type": failure.error_type.value}},
            )
            error = _error(failure.error_type, str(failure))
            consumed = {**failure.details} if failure.details else None
            if structure:
                consumed = {**(consumed or {}), **structure}
            if consumed is not None and data.ref.trace_id is not None:
                consumed["trace_id"] = data.ref.trace_id
            await asyncio.to_thread(
                self._store.fail_step, org, execution_id, key, attempt, error, consumed
            )
            raise ApplicationError(
                str(failure),
                type=failure.error_type.value,
                non_retryable=not failure.retryable,
            ) from failure
        except Exception as exc:
            node_log.warning(
                "node failed",
                extra={"fields": {**fields, "error_type": ErrorType.ACTIVITY_FAILED.value}},
            )
            error = _error(ErrorType.ACTIVITY_FAILED, f"{type(exc).__name__}: {exc}")
            await asyncio.to_thread(
                self._store.fail_step, org, execution_id, key, attempt, error, structure or None
            )
            raise ApplicationError(
                error["message"],
                type=ErrorType.ACTIVITY_FAILED.value,
                # Only failures known to be transient are retried; anything else is a bug that
                # another attempt would repeat.
                non_retryable=not isinstance(exc, TransientError | OSError),
            ) from exc
        size = payload_size(result.output)
        if size > MAX_PAYLOAD_BYTES:
            error = _error(
                ErrorType.PAYLOAD_TOO_LARGE,
                f"node output is {size} bytes; the limit is {MAX_PAYLOAD_BYTES}",
            )
            await asyncio.to_thread(
                self._store.fail_step, org, execution_id, key, attempt, error, structure or None
            )
            raise ApplicationError(
                error["message"], type=ErrorType.PAYLOAD_TOO_LARGE.value, non_retryable=True
            )
        details = {**(result.details or {}), **structure}
        if data.ref.trace_id is not None:
            details["trace_id"] = data.ref.trace_id
        if result.branch is not None:
            details["branch"] = result.branch
        await asyncio.to_thread(
            self._store.complete_step,
            org,
            execution_id,
            key,
            attempt,
            result.output,
            details or None,
        )
        duration_ms = round((time.perf_counter() - started) * 1000, 1)
        node_log.info("node completed", extra={"fields": {**fields, "duration_ms": duration_ms}})
        return NodeOutcome(output=result.output, branch=result.branch)

    @activity.defn(name=FINISH)
    async def finish_execution(self, data: FinishInput) -> StatusOutput:
        status = await asyncio.to_thread(
            self._store.finish_execution,
            data.ref.organization_id,
            data.ref.execution_id,
            data.status,
            data.output,
            data.error,
        )
        return StatusOutput(status=status)

    @activity.defn(name=CLOSE_STEPS)
    async def close_open_steps(self, data: CloseStepsInput) -> None:
        await asyncio.to_thread(
            self._store.close_open_steps,
            data.ref.organization_id,
            data.ref.execution_id,
            data.node_id,
            data.status,
            data.error,
        )

    @activity.defn(name=RECORD_SKIPPED)
    async def record_skipped_steps(self, data: SkippedInput) -> None:
        org, execution_id = data.ref.organization_id, data.ref.execution_id
        structure = _structure(data.iteration)
        structures: dict[str, dict[str, Any]] = {n: dict(structure) for n in data.node_ids}
        for node_id, branch_key in data.parents.items():
            # ADR-032: an unchosen path is listed under the Branch that did not take it
            parent = await asyncio.to_thread(self._store.step_id, org, execution_id, branch_key)
            if parent is not None and node_id in structures:
                structures[node_id] = {**structures[node_id], "parent_step_id": str(parent)}
        await asyncio.to_thread(
            self._store.record_skipped,
            org,
            execution_id,
            data.node_ids,
            data.reasons or None,
            structures,
        )

    @activity.defn(name=START_FOR_EACH)
    async def start_for_each(self, data: ForEachStartInput) -> ForEachStarted:
        """ADR-024: open the For-Each Step, resolve ``items`` and enforce the caps before any
        item runs. The elements are stored in the Step's input and read back by the body
        activities, so large item data never enters workflow history."""
        org, execution_id, node = data.ref.organization_id, data.ref.execution_id, data.node
        attempt = activity.info().attempt
        structure = _structure(data.iteration)
        item: Any = _MISSING
        if data.item_ref is not None:
            item = await asyncio.to_thread(
                self._store.load_item,
                org,
                execution_id,
                data.item_ref.step_key,
                data.item_ref.index,
            )
        scope = ReferenceScope(
            trigger_input=data.trigger_input,
            nodes=data.referenced,
            port_types=node.port_types,
            item=item,
        )
        step_input: dict[str, Any] = {"input": data.trigger_input, "upstream": data.upstream}
        await asyncio.to_thread(
            self._store.begin_step,
            org,
            execution_id,
            data.step_key,
            attempt,
            step_input,
            structure or None,
        )
        try:
            items = self._for_each_items(node, scope)
        except NodeExecutionError as failure:
            await asyncio.to_thread(
                self._store.fail_step,
                org,
                execution_id,
                data.step_key,
                attempt,
                _error(failure.error_type, str(failure)),
                structure or None,
            )
            raise ApplicationError(
                str(failure), type=failure.error_type.value, non_retryable=True
            ) from failure
        await asyncio.to_thread(
            self._store.begin_step,
            org,
            execution_id,
            data.step_key,
            attempt,
            {**step_input, "items": items},
            {**structure, "for_each": {"count": len(items)}},
        )
        step_id = await asyncio.to_thread(self._store.step_id, org, execution_id, data.step_key)
        return ForEachStarted(count=len(items), step_id=step_id, attempt=attempt)

    @staticmethod
    def _for_each_items(node: Any, scope: ReferenceScope) -> list[Any]:  # noqa: ANN401
        config = node.config
        resolved = resolve_argument("items", config.get("items"), scope)
        if not isinstance(resolved, list):
            raise NodeExecutionError(
                ErrorType.FOR_EACH_INVALID_ITEMS,
                f"For-Each {node.id!r}: items resolved to {type(resolved).__name__}, not a list",
            )
        limit = int(config.get("max_items", 20))
        if len(resolved) > limit:
            raise NodeExecutionError(
                ErrorType.FOR_EACH_TOO_MANY_ITEMS,
                f"For-Each {node.id!r}: {len(resolved)} items; max_items is {limit}",
            )
        for index, element in enumerate(resolved):
            if payload_size(element) > MAX_ITEM_BYTES:
                raise NodeExecutionError(
                    ErrorType.ITEM_TOO_LARGE,
                    f"For-Each {node.id!r}: item {index} is over {MAX_ITEM_BYTES} bytes",
                )
        return resolved

    @activity.defn(name=FINISH_FOR_EACH)
    async def finish_for_each(self, data: ForEachFinishInput) -> None:
        org, execution_id = data.ref.organization_id, data.ref.execution_id
        structure = _structure(data.iteration)
        if data.error is not None:
            await asyncio.to_thread(
                self._store.fail_step,
                org,
                execution_id,
                data.step_key,
                data.attempt,
                data.error,
                structure or None,
            )
            return
        output = {"results": data.results or [], "count": data.count, "failed": data.failed}
        await asyncio.to_thread(
            self._store.complete_step,
            org,
            execution_id,
            data.step_key,
            data.attempt,
            output,
            {**structure, "for_each": {"count": data.count, "failed": data.failed}},
        )

    @activity.defn(name=REQUEST_APPROVAL)
    async def request_approval(self, data: RequestApprovalInput) -> ApprovalTicket:
        return await asyncio.to_thread(
            self._store.create_approval_request,
            data.organization_id,
            data.execution_id,
            data.node_id,
            data.needed,
            self._approval_ttl,
        )

    @activity.defn(name=SETTLE_APPROVAL)
    async def settle_approval(self, data: SettleApprovalInput) -> ApprovalSettlement:
        return await asyncio.to_thread(
            self._store.settle_approval,
            data.organization_id,
            data.execution_id,
            data.request_id,
            expire=data.expire,
        )

    @activity.defn(name=RECONCILE)
    async def reconcile_executions(self, data: ReconcileInput) -> ReconcileResult:
        """Close open executions whose Temporal workflow ended without recording a result.
        Schedule it (or call it from any workflow) to run periodically; see ``worker.reconcile``."""
        done = await reconcile_open_executions(
            self._store, activity.client(), grace=timedelta(seconds=data.grace_seconds)
        )
        return ReconcileResult(reconciled=[r.execution_id for r in done])
