"""The generic interpreter workflow. Deterministic: all external work happens in activities.

It executes one validated workflow version node by node, following the graph. Nothing here reads
a clock, a database, the network or random numbers; control flow depends only on activity
results, which Temporal records in history and replays.
"""

import asyncio
import contextlib
import uuid
from datetime import timedelta
from typing import Any

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError
from temporalio.exceptions import CancelledError as TemporalCancelledError
from temporalio.exceptions import TimeoutError as TemporalTimeoutError

with workflow.unsafe.imports_passed_through():
    from agentflow_execution import (
        APPROVAL_SIGNAL,
        MAX_PAYLOAD_BYTES,
        SIGNAL_NAME,
        STATUS_QUERY_NAME,
        WORKFLOW_NAME,
        ApprovalStatus,
        ErrorType,
        ExecutionRequest,
        ExecutionResult,
        ExecutionStatus,
        SignalMessage,
        payload_size,
    )
    from worker.activities import execution as acts
    from worker.approvals import (
        ApprovalNeeded,
        ApprovalSettlement,
        ApprovalTicket,
        RequestApprovalInput,
        SettleApprovalInput,
    )
    from worker.messages import (
        BeginInput,
        CloseStepsInput,
        ExecutionRef,
        FinishInput,
        NodeOutcome,
        NodeRunInput,
        PlanInput,
        SkippedInput,
        StatusOutput,
    )
    from worker.plan import ExecutionPlan, PlanNode, live_sources
    from worker.store import StepStatus

# Versioning (docs/architecture/execution.md): every change to the command sequence of this
# workflow made after a release is guarded by ``workflow.patched(<id>)``; ids are never reused.
PATCH_CANCEL_DURING_BEGIN = "cancel-during-begin-v1"
PATCH_PAYLOAD_LIMITS = "payload-limits-v1"

DEFAULT_NODE_TIMEOUT = timedelta(minutes=5)
# State writes must survive a database blip: keep retrying with a capped backoff.
STATE_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=1),
    maximum_interval=timedelta(seconds=30),
    non_retryable_error_types=[ErrorType.EXECUTION_NOT_FOUND.value],
)
STATE_TIMEOUT = timedelta(seconds=30)
# While waiting for a person, re-read the request this often even without a signal, so a lost
# signal delays a resume by at most this long (the signal itself is only a fast wake-up).
APPROVAL_RECHECK_SECONDS = 300.0


class NodeFailedError(Exception):
    def __init__(self, node_id: str | None, error: dict[str, Any]) -> None:
        super().__init__(error["message"])
        self.node_id = node_id
        self.error = error


@workflow.defn(name=WORKFLOW_NAME)
class ExecutionWorkflow:
    def __init__(self) -> None:
        self._status = ExecutionStatus.PENDING
        self._signals: dict[str, SignalMessage] = {}  # by signal_id: redelivery is a no-op
        self._decided: set[str] = set()  # approval request ids a decision signal arrived for

    @workflow.query(name=STATUS_QUERY_NAME)
    def execution_state(self) -> str:
        return self._status.value

    @workflow.signal(name=SIGNAL_NAME)
    def deliver_signal(self, message: SignalMessage) -> None:
        """Generic signal intake. Approval semantics (ADR-014) are layered on top of this."""
        self._signals.setdefault(message.signal_id, message)
        if message.name == APPROVAL_SIGNAL:
            request_id = message.payload.get("request_id")
            if isinstance(request_id, str):
                self._decided.add(request_id)  # a wake-up only: the decision is read from the DB

    @workflow.run
    async def run(self, request: ExecutionRequest) -> ExecutionResult:
        ref = ExecutionRef(
            organization_id=request.organization_id,
            execution_id=request.execution_id,
            trace_id=request.trace_id,
        )
        if workflow.patched(PATCH_CANCEL_DURING_BEGIN):
            try:
                begun = await self._begin(ref)
            except asyncio.CancelledError:
                # Cancelled before or while the row was being marked RUNNING: still end it.
                await self._finish_cancelled(ref)
                raise
        else:
            begun = await self._begin_legacy(ref)
        if begun.status not in (ExecutionStatus.PENDING, ExecutionStatus.RUNNING):
            return ExecutionResult(status=begun.status)  # already finished: duplicate run
        self._status = ExecutionStatus.RUNNING
        try:
            async with asyncio.timeout(request.timeout_seconds):
                output = await self._execute(request, ref)
        except TimeoutError as expired:
            error = {
                "type": ErrorType.EXECUTION_TIMEOUT.value,
                "message": f"execution exceeded its {request.timeout_seconds}s timeout",
            }
            await self._close_steps(ref, None, StepStatus.FAILED, error)
            await self._finish(ref, ExecutionStatus.FAILED, None, error)
            raise ApplicationError(
                error["message"], type=error["type"], non_retryable=True
            ) from expired
        except asyncio.CancelledError:
            # Cancellation is delivered once; the cleanup activities below still run.
            await self._finish_cancelled(ref)
            raise
        except NodeFailedError as failure:
            await self._close_steps(ref, failure.node_id, StepStatus.FAILED, failure.error)
            await self._finish(ref, ExecutionStatus.FAILED, None, failure.error)
            raise ApplicationError(
                failure.error["message"], type=failure.error["type"], non_retryable=True
            ) from failure
        await self._finish(ref, ExecutionStatus.COMPLETED, output, None)
        return ExecutionResult(
            status=ExecutionStatus.COMPLETED,
            output=output,
            signals_received=[m.name for m in self._signals.values()],
        )

    async def _begin_legacy(self, ref: ExecutionRef) -> StatusOutput:
        """BEGIN as the first release ran it (kept so histories recorded before
        ``PATCH_CANCEL_DURING_BEGIN`` still replay)."""
        return await self._begin_activity(ref)

    async def _begin(self, ref: ExecutionRef) -> StatusOutput:
        try:
            return await self._begin_activity(ref)
        except ActivityError as failure:
            if isinstance(failure.cause, TemporalCancelledError):
                raise asyncio.CancelledError from failure
            raise

    async def _begin_activity(self, ref: ExecutionRef) -> StatusOutput:
        begun: StatusOutput = await workflow.execute_activity(
            acts.BEGIN,
            BeginInput(ref=ref, run_id=workflow.info().run_id),
            result_type=StatusOutput,
            start_to_close_timeout=STATE_TIMEOUT,
            retry_policy=STATE_RETRY,
        )
        return begun

    async def _finish_cancelled(self, ref: ExecutionRef) -> None:
        error = {
            "type": ErrorType.EXECUTION_CANCELLED.value,
            "message": "execution was cancelled",
        }
        await self._close_steps(ref, None, StepStatus.CANCELLED, error)
        await self._finish(ref, ExecutionStatus.CANCELLED, None, error)

    async def _execute(self, request: ExecutionRequest, ref: ExecutionRef) -> dict[str, Any]:
        try:
            plan = await workflow.execute_activity(
                acts.LOAD_PLAN,
                PlanInput(request=request),
                result_type=ExecutionPlan,
                start_to_close_timeout=STATE_TIMEOUT,
                retry_policy=STATE_RETRY,
            )
        except ActivityError as failure:
            if isinstance(failure.cause, TemporalCancelledError):
                raise asyncio.CancelledError from failure
            raise NodeFailedError(None, _describe(failure)) from failure
        outputs: dict[str, dict[str, Any]] = {}
        branches: dict[str, str | None] = {}
        executed: set[str] = set()
        skipped: list[str] = []
        for node in plan.nodes:
            if node.id in plan.entry_ids:
                upstream: dict[str, dict[str, Any]] = {}
            else:
                sources = live_sources(plan, node.id, executed, branches)
                if not sources:
                    skipped.append(node.id)
                    continue
                upstream = {source: outputs[source] for source in sources}
                size = payload_size(upstream)
                if size > MAX_PAYLOAD_BYTES and workflow.patched(PATCH_PAYLOAD_LIMITS):
                    raise NodeFailedError(
                        node.id,
                        {
                            "type": ErrorType.PAYLOAD_TOO_LARGE.value,
                            "message": f"upstream outputs are {size} bytes; "
                            f"the limit is {MAX_PAYLOAD_BYTES}",
                        },
                    )
            referenced = {nid: outputs[nid] for nid in node.reads if nid in outputs}
            outcome = await self._run_node(ref, node, request.trigger_input, upstream, referenced)
            outputs[node.id] = outcome.output
            branches[node.id] = outcome.branch
            executed.add(node.id)
        if skipped:
            await workflow.execute_activity(
                acts.RECORD_SKIPPED,
                SkippedInput(ref=ref, node_ids=skipped),
                start_to_close_timeout=STATE_TIMEOUT,
                retry_policy=STATE_RETRY,
            )
        output_ids = [n.id for n in plan.nodes if n.type == "output" and n.id in executed]
        if output_ids:
            # ADR-019: an `output` node names the result: exactly its input
            final = outputs[output_ids[0]]
        else:
            has_executed_successor = {e.source for e in plan.edges if e.target in executed}
            final = {nid: outputs[nid] for nid in outputs if nid not in has_executed_successor}
        size = payload_size(final)
        if size > MAX_PAYLOAD_BYTES and workflow.patched(PATCH_PAYLOAD_LIMITS):
            raise NodeFailedError(
                None,
                {
                    "type": ErrorType.PAYLOAD_TOO_LARGE.value,
                    "message": f"execution output is {size} bytes; "
                    f"the limit is {MAX_PAYLOAD_BYTES}",
                },
            )
        return final

    async def _run_node(
        self,
        ref: ExecutionRef,
        node: PlanNode,
        trigger_input: dict[str, Any],
        upstream: dict[str, dict[str, Any]],
        referenced: dict[str, dict[str, Any]],
    ) -> NodeOutcome:
        outcome = await self._call_node(ref, node, trigger_input, upstream, referenced, None)
        if outcome.approval is None:
            return outcome
        request_id = await self._await_approval(ref, node, outcome.approval)
        outcome = await self._call_node(ref, node, trigger_input, upstream, referenced, request_id)
        if outcome.approval is not None:  # approved, yet the node still wants an approval
            raise NodeFailedError(
                node.id,
                {
                    "type": ErrorType.TOOL_DENIED.value,
                    "message": "the approval did not cover this operation",
                },
            )
        return outcome

    async def _await_approval(
        self, ref: ExecutionRef, node: PlanNode, needed: ApprovalNeeded
    ) -> uuid.UUID:
        """Create the request, then wait for the signal or the expiry timer. The database decides:
        after every wake-up the request is read back, so a signal is never trusted on its own."""
        ticket: ApprovalTicket = await workflow.execute_activity(
            acts.REQUEST_APPROVAL,
            RequestApprovalInput(
                organization_id=ref.organization_id,
                execution_id=ref.execution_id,
                node_id=node.id,
                needed=needed,
            ),
            result_type=ApprovalTicket,
            start_to_close_timeout=STATE_TIMEOUT,
            retry_policy=STATE_RETRY,
        )
        self._status = ExecutionStatus.WAITING_APPROVAL
        key = str(ticket.request_id)
        deadline = workflow.time() + ticket.expires_in_seconds
        while True:
            remaining = deadline - workflow.time()
            if remaining > 0:
                with contextlib.suppress(TimeoutError):
                    await workflow.wait_condition(
                        lambda: key in self._decided,
                        timeout=min(remaining, APPROVAL_RECHECK_SECONDS),
                    )
            self._decided.discard(key)
            settled: ApprovalSettlement = await workflow.execute_activity(
                acts.SETTLE_APPROVAL,
                SettleApprovalInput(
                    organization_id=ref.organization_id,
                    execution_id=ref.execution_id,
                    request_id=ticket.request_id,
                    expire=deadline - workflow.time() <= 0,
                ),
                result_type=ApprovalSettlement,
                start_to_close_timeout=STATE_TIMEOUT,
                retry_policy=STATE_RETRY,
            )
            if settled.status is not ApprovalStatus.PENDING:
                break
        self._status = ExecutionStatus.RUNNING
        if settled.status is ApprovalStatus.REJECTED:
            raise NodeFailedError(
                node.id,
                {
                    "type": ErrorType.APPROVAL_REJECTED.value,
                    "message": "a person rejected the approval request",
                },
            )
        if settled.status is not ApprovalStatus.APPROVED:
            raise NodeFailedError(
                node.id,
                {
                    "type": ErrorType.APPROVAL_EXPIRED.value,
                    "message": "the approval request expired before anyone decided",
                },
            )
        return ticket.request_id

    async def _call_node(
        self,
        ref: ExecutionRef,
        node: PlanNode,
        trigger_input: dict[str, Any],
        upstream: dict[str, dict[str, Any]],
        referenced: dict[str, dict[str, Any]],
        approval_request_id: uuid.UUID | None,
    ) -> NodeOutcome:
        try:
            outcome: NodeOutcome = await workflow.execute_activity(
                acts.EXECUTE_NODE,
                NodeRunInput(
                    ref=ref,
                    node=node,
                    trigger_input=trigger_input,
                    upstream=upstream,
                    referenced=referenced,
                    approval_request_id=approval_request_id,
                ),
                result_type=NodeOutcome,
                start_to_close_timeout=(
                    timedelta(seconds=node.timeout_seconds)
                    if node.timeout_seconds
                    else DEFAULT_NODE_TIMEOUT
                ),
                retry_policy=RetryPolicy(
                    maximum_attempts=node.max_attempts,
                    # constant delay between attempts: the schema's retry_backoff_seconds
                    initial_interval=timedelta(seconds=max(node.retry_backoff_seconds, 1)),
                    backoff_coefficient=1.0,
                ),
            )
            return outcome
        except ActivityError as failure:
            if isinstance(failure.cause, TemporalCancelledError):
                raise asyncio.CancelledError from failure  # cancelled from outside, not a failure
            raise NodeFailedError(node.id, _describe(failure)) from failure

    async def _close_steps(
        self,
        ref: ExecutionRef,
        node_id: str | None,
        status: StepStatus,
        error: dict[str, Any] | None,
    ) -> None:
        await workflow.execute_activity(
            acts.CLOSE_STEPS,
            CloseStepsInput(ref=ref, node_id=node_id, status=status, error=error),
            start_to_close_timeout=STATE_TIMEOUT,
            retry_policy=STATE_RETRY,
        )

    async def _finish(
        self,
        ref: ExecutionRef,
        status: ExecutionStatus,
        output: dict[str, Any] | None,
        error: dict[str, Any] | None,
    ) -> None:
        await workflow.execute_activity(
            acts.FINISH,
            FinishInput(ref=ref, status=status, output=output, error=error),
            result_type=StatusOutput,
            start_to_close_timeout=STATE_TIMEOUT,
            retry_policy=STATE_RETRY,
        )
        self._status = status


def _describe(failure: BaseException) -> dict[str, Any]:
    cause = failure.__cause__
    if isinstance(cause, TemporalTimeoutError):
        return {
            "type": ErrorType.ACTIVITY_TIMEOUT.value,
            "message": f"activity timed out ({cause.type.name if cause.type else 'timeout'})",
        }
    if isinstance(cause, ApplicationError):
        return {"type": cause.type or ErrorType.ACTIVITY_FAILED.value, "message": cause.message}
    return {"type": ErrorType.ACTIVITY_FAILED.value, "message": str(cause or failure)}
