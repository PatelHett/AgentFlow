"""The generic interpreter workflow. Deterministic: all external work happens in activities.

It executes one validated workflow version node by node, following the graph. Nothing here reads
a clock, a database, the network or random numbers; control flow depends only on activity
results, which Temporal records in history and replays.
"""

import asyncio
import contextlib
import uuid
from dataclasses import dataclass, field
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
        ForEachFinishInput,
        ForEachStarted,
        ForEachStartInput,
        ItemRef,
        IterationInfo,
        JoinStatus,
        NodeOutcome,
        NodeRunInput,
        PlanInput,
        SkippedInput,
        StatusOutput,
    )
    from worker.plan import FOR_EACH_TYPE, JOIN_TYPE, ExecutionPlan, PlanNode, live_sources
    from worker.store import StepStatus

# Versioning (docs/architecture/execution.md): every change to the command sequence of this
# workflow made after a release is guarded by ``workflow.patched(<id>)``; ids are never reused.
PATCH_CANCEL_DURING_BEGIN = "cancel-during-begin-v1"
PATCH_PAYLOAD_LIMITS = "payload-limits-v1"
# ADR-024: the interpreter with Branch cases, fan-out, Join and For-Each. Executions started
# before it keep the sequential interpreter (`_execute_legacy`) when they are replayed.
PATCH_CONTROL_FLOW = "control-flow-v1"

# ADR-024 limits, enforced here (never by prompts or data)
MAX_PARALLEL_STEPS = 10
MAX_STEPS = 1000
MAX_BODY_EXECUTIONS = 200
# Temporal fails a workflow at 51,200 history events; stop well before it. One activity is
# about six events, plus the markers and timers around it.
EVENTS_PER_ACTIVITY = 6
HISTORY_ESTIMATE_LIMIT = 40_000
FAILURE_GRACE = timedelta(seconds=30)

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


@dataclass
class _State:
    """What became of one node in one graph level (ADR-024)."""

    status: str  # "completed" | "skipped" | "failed"
    output: dict[str, Any] | None = None
    branch: str | None = None
    origins: frozenset[str] = frozenset()  # the FAILED nodes a failed/propagated state traces to
    error: dict[str, Any] | None = None


@dataclass
class _Run:
    """One graph level being interpreted: the top-level plan or one For-Each iteration."""

    plan: ExecutionPlan
    prefix: str = ""  # step-key prefix: `<for_each>[<i>]/` inside an iteration
    parent: "_Run | None" = None
    item_ref: ItemRef | None = None
    iteration: IterationInfo | None = None
    states: dict[str, _State] = field(default_factory=dict)
    failures: dict[str, NodeFailedError] = field(default_factory=dict)
    absorbed: set[str] = field(default_factory=set)
    skipped: dict[str, str] = field(default_factory=dict)  # node id -> skip reason
    abort: NodeFailedError | None = None

    def output_of(self, node_id: str) -> dict[str, Any] | None:
        state = self.states.get(node_id)
        if state is not None:
            return state.output if state.status == "completed" else None
        return self.parent.output_of(node_id) if self.parent is not None else None


@workflow.defn(name=WORKFLOW_NAME)
class ExecutionWorkflow:
    def __init__(self) -> None:
        self._status = ExecutionStatus.PENDING
        self._signals: dict[str, SignalMessage] = {}  # by signal_id: redelivery is a no-op
        self._decided: set[str] = set()  # approval request ids a decision signal arrived for
        self._v2 = False  # the ADR-024 interpreter is in use (set once the plan is loaded)
        self._on_failure = "fail_fast"
        self._steps = 0  # Steps started so far (ADR-024: at most MAX_STEPS)
        self._events = 0  # running estimate of history events
        self._iterations = 0  # For-Each body executions so far (at most MAX_BODY_EXECUTIONS)
        self._slots = asyncio.Semaphore(MAX_PARALLEL_STEPS)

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
            if self._v2:  # ADR-024: paths still running when the Execution failed are cancelled
                cancelled = {
                    "type": ErrorType.EXECUTION_CANCELLED.value,
                    "message": "cancelled because another path failed",
                }
                await self._close_steps(ref, None, StepStatus.CANCELLED, cancelled)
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

    async def _load_plan(self, request: ExecutionRequest) -> ExecutionPlan:
        try:
            plan: ExecutionPlan = await workflow.execute_activity(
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
        return plan

    async def _execute(self, request: ExecutionRequest, ref: ExecutionRef) -> dict[str, Any]:
        if not workflow.patched(PATCH_CONTROL_FLOW):
            return await self._execute_legacy(request, ref)
        self._v2 = True
        self._on_failure = request.on_failure
        plan = await self._load_plan(request)
        self._request = request
        self._ref = ref
        top = _Run(plan=plan)
        await self._run_graph(top)
        outputs = {i: st.output or {} for i, st in top.states.items() if st.status == "completed"}
        output_ids = [n.id for n in plan.nodes if n.type == "output" and n.id in outputs]
        if output_ids:
            # ADR-019: an `output` node names the result: exactly its input
            final = outputs[output_ids[0]]
        else:
            has_executed_successor = {e.source for e in plan.edges if e.target in outputs}
            final = {n: o for n, o in outputs.items() if n not in has_executed_successor}
        size = payload_size(final)
        if size > MAX_PAYLOAD_BYTES:
            raise NodeFailedError(
                None,
                {
                    "type": ErrorType.PAYLOAD_TOO_LARGE.value,
                    "message": f"execution output is {size} bytes; "
                    f"the limit is {MAX_PAYLOAD_BYTES}",
                },
            )
        return final

    async def _execute_legacy(self, request: ExecutionRequest, ref: ExecutionRef) -> dict[str, Any]:
        plan = await self._load_plan(request)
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

    # --- ADR-024 interpreter -----------------------------------------------------------------

    async def _run_graph(self, run: _Run) -> None:
        """Interpret one graph level. Every node is a task created in plan order (so start order
        is deterministic) that waits for its predecessors; independent nodes run concurrently.
        Raises ``NodeFailedError`` for a failure no Join absorbed."""
        total = len(run.plan.nodes)
        tasks = [asyncio.ensure_future(self._drive(run, node)) for node in run.plan.nodes]
        try:
            await workflow.wait_condition(lambda: len(run.states) == total or run.abort is not None)
            if run.abort is not None and len(run.states) < total:
                if self._on_failure == "finish_siblings":
                    with contextlib.suppress(TimeoutError):
                        await workflow.wait_condition(
                            lambda: len(run.states) == total, timeout=FAILURE_GRACE.total_seconds()
                        )
                self._mark_unsettled_joins(run)
        except BaseException:
            for task in tasks:  # cancelled or timed out from outside: stop every path
                task.cancel()
            raise
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self._record_skipped(run)
        if run.abort is not None:
            raise run.abort
        for node_id, failure in run.failures.items():
            if node_id not in run.absorbed:
                raise failure

    def _mark_unsettled_joins(self, run: _Run) -> None:
        for node in run.plan.nodes:
            if node.type != JOIN_TYPE or node.id in run.states:
                continue
            sources = {e.source for e in run.plan.edges if e.target == node.id}
            if any(
                run.states.get(s) is not None and run.states[s].status == "failed" for s in sources
            ):
                run.skipped[node.id] = "upstream_failed"

    async def _record_skipped(self, run: _Run) -> None:
        if not run.skipped:
            return
        order = [n.id for n in run.plan.nodes if n.id in run.skipped]
        await workflow.execute_activity(
            acts.RECORD_SKIPPED,
            SkippedInput(
                ref=self._ref,
                node_ids=[run.prefix + i for i in order],
                reasons={run.prefix + i: run.skipped[i] for i in order},
                iteration=run.iteration,
                parents=self._branch_parents(run, order),
            ),
            start_to_close_timeout=STATE_TIMEOUT,
            retry_policy=STATE_RETRY,
        )

    @staticmethod
    def _branch_parents(run: _Run, skipped: list[str]) -> dict[str, str]:
        """For each top-level node skipped because a Branch did not choose its edge, that Branch
        (ADR-032 lists the unchosen path under it). Iteration Steps stay under their For-Each."""
        if run.iteration is not None:
            return {}
        parents: dict[str, str] = {}
        for node_id in skipped:
            if run.skipped[node_id] != "branch_not_taken":
                continue
            for edge in run.plan.edges:
                state = run.states.get(edge.source)
                if (
                    edge.target == node_id
                    and state is not None
                    and state.status == "completed"
                    and state.branch is not None
                    and edge.handle is not None
                    and edge.handle != state.branch
                ):
                    parents[node_id] = edge.source
                    break
        return parents

    def _absorbable(self, run: _Run, node_id: str) -> bool:
        """Whether a Join with policy `any` or `optional` lies downstream, so the failure of this
        node may still be tolerated and the siblings need not be cancelled yet."""
        by_id = {n.id: n for n in run.plan.nodes}
        seen: set[str] = set()
        queue = [node_id]
        while queue:
            current = queue.pop()
            for edge in run.plan.edges:
                if edge.source != current or edge.target in seen:
                    continue
                seen.add(edge.target)
                target = by_id[edge.target]
                if target.type == JOIN_TYPE and target.config.get("policy", "all") != "all":
                    return True
                queue.append(edge.target)
        return False

    @staticmethod
    def _path(run: _Run, edge: Any) -> str:  # noqa: ANN401
        state = run.states.get(edge.source)
        if state is None:
            return "pending"
        if state.status != "completed":
            return state.status
        if edge.handle is None or state.branch is None or edge.handle == state.branch:
            return "completed"
        return "skipped"

    async def _drive(self, run: _Run, node: PlanNode) -> None:
        try:
            state = await self._settle(run, node)
        except NodeFailedError as failure:
            state = self._failed_here(run, node, failure)
        except Exception as unexpected:  # a bug must fail the node, never hang the run
            crash = NodeFailedError(
                run.prefix + node.id,
                {"type": ErrorType.ACTIVITY_FAILED.value, "message": str(unexpected)},
            )
            state = self._failed_here(run, node, crash)
        run.states[node.id] = state
        if (
            state.status == "failed"
            and node.id in run.failures
            and run.abort is None
            and not self._absorbable(run, node.id)
        ):
            run.abort = run.failures[node.id]

    @staticmethod
    def _failed_here(run: _Run, node: PlanNode, failure: NodeFailedError) -> _State:
        run.failures[node.id] = failure
        return _State("failed", origins=frozenset({node.id}), error=failure.error)

    async def _settle(self, run: _Run, node: PlanNode) -> _State:
        incoming = [e for e in run.plan.edges if e.target == node.id]
        if node.id in run.plan.entry_ids:
            return await self._execute_one(run, node, {}, None)
        if not incoming:  # a trigger this execution does not start from
            run.skipped[node.id] = "branch_not_taken"
            return _State("skipped")
        sources = sorted({e.source for e in incoming})
        is_join = node.type == JOIN_TYPE
        policy = str(node.config.get("policy", "all")) if is_join else "all"
        if is_join and policy == "any":
            await workflow.wait_condition(
                lambda: any(self._path(run, e) == "completed" for e in incoming)
                or all(s in run.states for s in sources)
            )
        else:
            await workflow.wait_condition(lambda: all(s in run.states for s in sources))
        completed = sorted({e.source for e in incoming if self._path(run, e) == "completed"})
        failed = sorted({e.source for e in incoming if self._path(run, e) == "failed"})
        skipped = sorted(
            {e.source for e in incoming if self._path(run, e) == "skipped"} - set(completed)
        )
        if not is_join:
            if failed:
                return self._propagate(run, failed)
            if not completed:
                run.skipped[node.id] = "branch_not_taken"
                return _State("skipped")
            upstream = {s: run.states[s].output or {} for s in completed}
            size = payload_size(upstream)
            if size > MAX_PAYLOAD_BYTES:
                raise NodeFailedError(
                    run.prefix + node.id,
                    {
                        "type": ErrorType.PAYLOAD_TOO_LARGE.value,
                        "message": f"upstream outputs are {size} bytes; "
                        f"the limit is {MAX_PAYLOAD_BYTES}",
                    },
                )
            return await self._execute_one(run, node, upstream, None)
        return await self._settle_join(run, node, incoming, policy, completed, skipped, failed)

    def _propagate(self, run: _Run, failed: list[str], node: PlanNode | None = None) -> _State:
        origins: frozenset[str] = frozenset().union(*(run.states[s].origins for s in failed))
        first = next((run.states[s].error for s in failed if run.states[s].error), None)
        if node is not None:
            run.skipped[node.id] = "upstream_failed"
        return _State("failed", origins=origins, error=first)

    async def _settle_join(
        self,
        run: _Run,
        node: PlanNode,
        incoming: list[Any],
        policy: str,
        completed: list[str],
        skipped: list[str],
        failed: list[str],
    ) -> _State:
        fail = False
        if policy == "any":
            if not completed:
                if not failed:
                    run.skipped[node.id] = "branch_not_taken"
                    return _State("skipped")
                fail = True  # every path failed
        elif policy == "optional":
            required = {e.source for e in incoming if not e.optional}
            if required & set(failed):
                return self._propagate(run, sorted(required & set(failed)), node)
            if (required & set(skipped)) or not completed:
                run.skipped[node.id] = "branch_not_taken"
                return _State("skipped")
        else:
            if failed:
                return self._propagate(run, failed, node)
            if not completed:
                run.skipped[node.id] = "branch_not_taken"
                return _State("skipped")
        run.absorbed |= set().union(*(run.states[s].origins for s in failed))
        errors = {s: str((run.states[s].error or {}).get("message", "")) for s in failed}
        status = JoinStatus(
            policy=policy,
            completed=completed,
            skipped=skipped,
            failed=failed,
            errors=errors,
            fail=fail,
        )
        upstream = {s: run.states[s].output or {} for s in completed}
        size = payload_size(upstream)
        if size > MAX_PAYLOAD_BYTES:
            raise NodeFailedError(
                run.prefix + node.id,
                {
                    "type": ErrorType.PAYLOAD_TOO_LARGE.value,
                    "message": f"upstream outputs are {size} bytes; "
                    f"the limit is {MAX_PAYLOAD_BYTES}",
                },
            )
        return await self._execute_one(run, node, upstream, status)

    def _charge(self, key: str, activities: int = 1) -> None:
        """Count a Step and the history events it will add; fail before a limit is reached."""
        self._steps += 1
        self._events += activities * EVENTS_PER_ACTIVITY
        if self._steps > MAX_STEPS or self._events > HISTORY_ESTIMATE_LIMIT:
            raise NodeFailedError(
                key,
                {
                    "type": ErrorType.EXECUTION_TOO_LARGE.value,
                    "message": f"the execution would exceed {MAX_STEPS} Steps "
                    f"({self._steps} started, about {self._events} history events)",
                },
            )

    async def _execute_one(
        self,
        run: _Run,
        node: PlanNode,
        upstream: dict[str, dict[str, Any]],
        join: JoinStatus | None,
    ) -> _State:
        key = run.prefix + node.id
        self._charge(key, 2 if node.type == FOR_EACH_TYPE else 1)
        referenced = {nid: out for nid in node.reads if (out := run.output_of(nid)) is not None}
        if node.type == FOR_EACH_TYPE:
            return _State("completed", await self._run_for_each(run, node, upstream, referenced))
        outcome = await self._run_node_v2(run, node, upstream, referenced, join)
        return _State("completed", outcome.output, outcome.branch)

    async def _run_node_v2(
        self,
        run: _Run,
        node: PlanNode,
        upstream: dict[str, dict[str, Any]],
        referenced: dict[str, dict[str, Any]],
        join: JoinStatus | None,
    ) -> NodeOutcome:
        key = run.prefix + node.id
        outcome = await self._call_node_v2(run, node, upstream, referenced, join, None)
        if outcome.approval is None:
            return outcome
        request_id = await self._await_approval(self._ref, node, outcome.approval, key)
        outcome = await self._call_node_v2(run, node, upstream, referenced, join, request_id)
        if outcome.approval is not None:
            raise NodeFailedError(
                key,
                {
                    "type": ErrorType.TOOL_DENIED.value,
                    "message": "the approval did not cover this operation",
                },
            )
        return outcome

    async def _call_node_v2(
        self,
        run: _Run,
        node: PlanNode,
        upstream: dict[str, dict[str, Any]],
        referenced: dict[str, dict[str, Any]],
        join: JoinStatus | None,
        approval_request_id: uuid.UUID | None,
    ) -> NodeOutcome:
        key = run.prefix + node.id
        iteration = (
            run.iteration.model_copy(update={"is_entry": node.id in run.plan.entry_ids})
            if run.iteration is not None
            else None
        )
        try:
            async with self._slots:  # ADR-024: at most MAX_PARALLEL_STEPS running Steps
                outcome: NodeOutcome = await workflow.execute_activity(
                    acts.EXECUTE_NODE,
                    NodeRunInput(
                        ref=self._ref,
                        node=node,
                        trigger_input=self._request.trigger_input,
                        upstream=upstream,
                        referenced=referenced,
                        approval_request_id=approval_request_id,
                        step_key=key if run.prefix else None,
                        item_ref=run.item_ref,
                        iteration=iteration,
                        join=join,
                    ),
                    result_type=NodeOutcome,
                    start_to_close_timeout=(
                        timedelta(seconds=node.timeout_seconds)
                        if node.timeout_seconds
                        else DEFAULT_NODE_TIMEOUT
                    ),
                    retry_policy=RetryPolicy(
                        maximum_attempts=node.max_attempts,
                        initial_interval=timedelta(seconds=max(node.retry_backoff_seconds, 1)),
                        backoff_coefficient=1.0,
                    ),
                )
            return outcome
        except ActivityError as failure:
            if isinstance(failure.cause, TemporalCancelledError):
                raise asyncio.CancelledError from failure
            raise NodeFailedError(key, _describe(failure)) from failure

    async def _run_for_each(
        self,
        run: _Run,
        node: PlanNode,
        upstream: dict[str, dict[str, Any]],
        referenced: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        key = run.prefix + node.id
        body = node.body
        if body is None:
            raise NodeFailedError(
                key, {"type": ErrorType.WORKFLOW_INVALID.value, "message": "For-Each has no body"}
            )
        try:
            started: ForEachStarted = await workflow.execute_activity(
                acts.START_FOR_EACH,
                ForEachStartInput(
                    ref=self._ref,
                    node=node,
                    step_key=key,
                    trigger_input=self._request.trigger_input,
                    upstream=upstream,
                    referenced=referenced,
                    item_ref=run.item_ref,
                    iteration=run.iteration,
                ),
                result_type=ForEachStarted,
                start_to_close_timeout=DEFAULT_NODE_TIMEOUT,
                retry_policy=STATE_RETRY,
            )
        except ActivityError as failure:
            if isinstance(failure.cause, TemporalCancelledError):
                raise asyncio.CancelledError from failure
            raise NodeFailedError(key, _describe(failure)) from failure
        count = started.count
        if self._iterations + count > MAX_BODY_EXECUTIONS:
            error = {
                "type": ErrorType.EXECUTION_TOO_LARGE.value,
                "message": f"For-Each {node.id!r} would run {self._iterations + count} body "
                f"executions; the limit is {MAX_BODY_EXECUTIONS}",
            }
            await self._finish_for_each(run, key, started, error=error)
            raise NodeFailedError(key, error)
        on_failure = str(node.config.get("on_item_failure", "fail_fast"))
        semaphore = asyncio.Semaphore(max(int(node.config.get("concurrency", 1)), 1))
        results: list[Any] = [None] * count
        failures: dict[int, dict[str, Any]] = {}
        stopped: list[int] = []

        async def one(index: int) -> None:
            async with semaphore:  # items are dispatched in index order
                if stopped:
                    return
                self._iterations += 1
                sub = _Run(
                    plan=body,
                    prefix=f"{key}[{index}]/",
                    parent=run,
                    item_ref=ItemRef(step_key=key, index=index),
                    iteration=IterationInfo(
                        index=index,
                        total=count,
                        parent_step_id=started.step_id,
                        for_each_id=node.id,
                    ),
                )
                try:
                    await self._run_graph(sub)
                except NodeFailedError as failure:
                    failures[index] = failure.error
                    results[index] = {
                        "error": {
                            "type": failure.error["type"],
                            "message": failure.error["message"],
                        }
                    }
                    if on_failure == "fail_fast":
                        stopped.append(index)
                    return
                exit_state = sub.states.get(body.exit_ids[0]) if body.exit_ids else None
                if exit_state is not None and exit_state.status == "completed":
                    results[index] = exit_state.output

        tasks = [asyncio.ensure_future(one(i)) for i in range(count)]
        try:
            await workflow.wait_condition(lambda: bool(stopped) or all(t.done() for t in tasks))
        except BaseException:
            for task in tasks:
                task.cancel()
            raise
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if stopped:
            first = failures[stopped[0]]
            error = {
                "type": first["type"],
                "message": f"item {stopped[0]} failed: {first['message']}",
            }
            await self._finish_for_each(run, key, started, error=error)
            raise NodeFailedError(key, error)
        output = {"results": results, "count": count, "failed": len(failures)}
        size = payload_size(output)
        if size > MAX_PAYLOAD_BYTES:
            error = {
                "type": ErrorType.PAYLOAD_TOO_LARGE.value,
                "message": f"For-Each results are {size} bytes; the limit is {MAX_PAYLOAD_BYTES}",
            }
            await self._finish_for_each(run, key, started, error=error)
            raise NodeFailedError(key, error)
        await self._finish_for_each(
            run, key, started, results=results, count=count, failed=len(failures)
        )
        return output

    async def _finish_for_each(
        self,
        run: _Run,
        key: str,
        started: ForEachStarted,
        *,
        results: list[Any] | None = None,
        count: int = 0,
        failed: int = 0,
        error: dict[str, Any] | None = None,
    ) -> None:
        await workflow.execute_activity(
            acts.FINISH_FOR_EACH,
            ForEachFinishInput(
                ref=self._ref,
                step_key=key,
                attempt=started.attempt,
                results=results,
                count=count,
                failed=failed,
                error=error,
                iteration=run.iteration,
            ),
            start_to_close_timeout=STATE_TIMEOUT,
            retry_policy=STATE_RETRY,
        )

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
        self, ref: ExecutionRef, node: PlanNode, needed: ApprovalNeeded, key: str | None = None
    ) -> uuid.UUID:
        """Create the request, then wait for the signal or the expiry timer. The database decides:
        after every wake-up the request is read back, so a signal is never trusted on its own."""
        ticket: ApprovalTicket = await workflow.execute_activity(
            acts.REQUEST_APPROVAL,
            RequestApprovalInput(
                organization_id=ref.organization_id,
                execution_id=ref.execution_id,
                node_id=key or node.id,  # a body Step needs its own approval (ADR-024)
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
