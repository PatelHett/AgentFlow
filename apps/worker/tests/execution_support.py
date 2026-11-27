"""Helpers shared by the worker's execution tests: graph builders, an in-memory store, a harness.

The in-memory store implements the same ``ExecutionStore`` port as the Postgres adapter; the
Postgres adapter itself is exercised against the real migrated schema in ``tests/persistence``.
"""

import datetime as dt
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from temporalio.client import Client, WorkflowHandle
from temporalio.worker import Worker

from agentflow_execution import (
    ApprovalStatus,
    ExecutionRequest,
    ExecutionResult,
    ExecutionStatus,
    ScheduledRunRequest,
    start_execution,
    workflow_id_for,
)
from agentflow_tools import ToolRunner
from worker.approvals import ApprovalNeeded, ApprovalSettlement, ApprovalTicket
from worker.errors import ExecutionNotFoundError
from worker.registry import NodeRegistry
from worker.runtime import build_worker
from worker.store import (
    OpenExecution,
    RecordedScheduledRun,
    StepStatus,
    StoredStep,
    VersionDefinition,
)
from workflow_validation import IntegrationConnection

ORG = uuid.UUID("00000000-0000-0000-0000-0000000000a1")
OWNER = uuid.UUID("00000000-0000-0000-0000-0000000000b1")  # the acting user (ADR-033)


def node(
    node_id: str,
    node_type: str,
    config: dict[str, Any] | None = None,
    *,
    timeout_seconds: int | None = None,
    max_attempts: int = 1,
    retry_backoff_seconds: int = 0,
) -> dict[str, Any]:
    category = node_type.split(".")[0]
    category = {"approval": "action", "trigger": "trigger"}.get(category, category)
    return {
        "id": node_id,
        "type": node_type,
        "category": category,
        "config": config if config is not None else {},
        "inputs": [],
        "outputs": [],
        "metadata": {"label": node_id, "description": None, "position": {"x": 0, "y": 0}},
        "execution": {
            "timeout_seconds": timeout_seconds,
            "max_attempts": max_attempts,
            "retry_backoff_seconds": retry_backoff_seconds,
        },
    }


def edge(source: str, target: str, handle: str | None = None) -> dict[str, Any]:
    return {"id": f"{source}-{target}", "source": source, "target": target, "source_handle": handle}


def graph(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> dict[str, Any]:
    return {"schema_version": "1.0", "nodes": nodes, "edges": edges}


def trigger() -> dict[str, Any]:
    return node("start", "trigger.manual")


def linear(*middle: dict[str, Any]) -> dict[str, Any]:
    """trigger -> middle[0] -> middle[1] ..."""
    nodes = [trigger(), *middle]
    edges = [edge(a["id"], b["id"]) for a, b in zip(nodes, nodes[1:], strict=False)]
    return graph(nodes, edges)


@dataclass
class StepRow:
    status: StepStatus
    input: dict[str, Any] | None = None
    output: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    details: dict[str, Any] | None = None


@dataclass
class ApprovalRow:
    id: uuid.UUID
    execution_id: uuid.UUID
    node_id: str
    requested_action: dict[str, Any]
    context: dict[str, Any]
    ttl_seconds: int
    tool_name: str | None = None
    arguments_digest: str | None = None
    status: ApprovalStatus = ApprovalStatus.PENDING
    decided_by_id: uuid.UUID | None = None
    comment: str | None = None


_OPEN = (ExecutionStatus.PENDING, ExecutionStatus.RUNNING, ExecutionStatus.WAITING_APPROVAL)


@dataclass
class InMemoryExecutionStore:
    versions: dict[uuid.UUID, VersionDefinition] = field(default_factory=dict)
    statuses: dict[uuid.UUID, ExecutionStatus] = field(default_factory=dict)
    outputs: dict[uuid.UUID, dict[str, Any] | None] = field(default_factory=dict)
    errors: dict[uuid.UUID, dict[str, Any] | None] = field(default_factory=dict)
    run_ids: dict[uuid.UUID, str] = field(default_factory=dict)
    steps: dict[tuple[uuid.UUID, str, int], StepRow] = field(default_factory=dict)
    finish_calls: int = 0
    approvals: dict[uuid.UUID, ApprovalRow] = field(default_factory=dict)
    created: dict[uuid.UUID, dt.datetime] = field(default_factory=dict)
    step_ids: dict[tuple[uuid.UUID, str], uuid.UUID] = field(default_factory=dict)

    def add_version(
        self,
        definition: dict[str, Any],
        connections: tuple[IntegrationConnection, ...] = (),
    ) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
        """Register a workflow version and a PENDING execution; returns (wf, version, execution)."""
        workflow_id, version_id, execution_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        self.versions[version_id] = VersionDefinition(definition, connections)
        self.statuses[execution_id] = ExecutionStatus.PENDING
        self.created[execution_id] = dt.datetime.now(dt.UTC)
        return workflow_id, version_id, execution_id

    def list_open_executions(
        self, created_before: dt.datetime, after: uuid.UUID | None, limit: int
    ) -> list[OpenExecution]:
        ids = sorted(
            e
            for e, status in self.statuses.items()
            if status in _OPEN
            and self.created.get(e, created_before) < created_before
            and (after is None or e > after)
        )
        return [OpenExecution(ORG, e, workflow_id_for(e)) for e in ids[:limit]]

    # --- ExecutionStore port -------------------------------------------------------------

    def load_version(
        self,
        organization_id: uuid.UUID,
        workflow_id: uuid.UUID,
        version_id: uuid.UUID,
        execution_id: uuid.UUID | None = None,
    ) -> VersionDefinition | None:
        return self.versions.get(version_id)

    def mark_running(
        self, organization_id: uuid.UUID, execution_id: uuid.UUID, run_id: str
    ) -> ExecutionStatus:
        current = self._status(execution_id)
        if current in (ExecutionStatus.PENDING, ExecutionStatus.RUNNING):
            self.statuses[execution_id] = ExecutionStatus.RUNNING
            self.run_ids[execution_id] = run_id
        return self.statuses[execution_id]

    def finish_execution(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        status: ExecutionStatus,
        output: dict[str, Any] | None,
        error: dict[str, Any] | None,
    ) -> ExecutionStatus:
        self.finish_calls += 1
        if self._status(execution_id) in _OPEN:
            self.statuses[execution_id] = status
            self.outputs[execution_id] = output
            self.errors[execution_id] = error
            for request in self.approvals.values():  # nobody can decide it any more
                if (
                    request.execution_id == execution_id
                    and request.status is ApprovalStatus.PENDING
                ):
                    request.status = ApprovalStatus.EXPIRED
        return self.statuses[execution_id]

    def begin_step(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        node_id: str,
        attempt: int,
        step_input: dict[str, Any],
        details: dict[str, Any] | None = None,
    ) -> None:
        self._status(execution_id)
        self.steps[(execution_id, node_id, attempt)] = StepRow(
            StepStatus.RUNNING, step_input, details=details
        )
        self.step_ids.setdefault((execution_id, node_id), uuid.uuid4())

    def complete_step(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        node_id: str,
        attempt: int,
        output: dict[str, Any],
        details: dict[str, Any] | None,
    ) -> None:
        row = self.steps[(execution_id, node_id, attempt)]
        row.status, row.output, row.details = StepStatus.COMPLETED, output, details

    def fail_step(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        node_id: str,
        attempt: int,
        error: dict[str, Any],
        details: dict[str, Any] | None = None,
    ) -> None:
        row = self.steps[(execution_id, node_id, attempt)]
        row.status, row.error, row.details = StepStatus.FAILED, error, details

    def completed_step(
        self, organization_id: uuid.UUID, execution_id: uuid.UUID, node_id: str
    ) -> StoredStep | None:
        for (exec_id, step_node, _), row in self.steps.items():
            if (
                exec_id == execution_id
                and step_node == node_id
                and row.status is StepStatus.COMPLETED
            ):
                return StoredStep(output=row.output or {}, details=row.details)
        return None

    def close_open_steps(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        node_id: str | None,
        status: StepStatus,
        error: dict[str, Any] | None,
    ) -> None:
        for (exec_id, step_node, _), row in self.steps.items():
            is_open = row.status in (
                StepStatus.PENDING,
                StepStatus.RUNNING,
                StepStatus.WAITING_APPROVAL,
            )
            if exec_id == execution_id and node_id in (None, step_node) and is_open:
                row.status, row.error = status, error

    def checkpoint_evaluation(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        node_id: str,
        attempt: int,
        evaluation: dict[str, Any],
    ) -> None:
        row = self.steps[(execution_id, node_id, attempt)]
        if row.status in (StepStatus.PENDING, StepStatus.RUNNING, StepStatus.WAITING_APPROVAL):
            row.details = {**(row.details or {}), "evaluation": evaluation}

    def recorded_evaluation(
        self, organization_id: uuid.UUID, execution_id: uuid.UUID, node_id: str
    ) -> dict[str, Any] | None:
        rows = sorted(
            (a, row)
            for (e, n, a), row in self.steps.items()
            if e == execution_id and n == node_id and row.status is not StepStatus.COMPLETED
        )
        for _, row in reversed(rows):
            found = (row.details or {}).get("evaluation")
            if isinstance(found, dict):
                return found
        return None

    def record_skipped(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        node_ids: list[str],
        reasons: dict[str, str] | None = None,
        structures: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        for node_id in node_ids:
            reason = (reasons or {}).get(node_id, "branch not taken")
            self.steps.setdefault(
                (execution_id, node_id, 1),
                StepRow(
                    StepStatus.SKIPPED,
                    details={"skip_reason": reason, **((structures or {}).get(node_id) or {})},
                ),
            )

    def step_id(
        self, organization_id: uuid.UUID, execution_id: uuid.UUID, node_id: str
    ) -> uuid.UUID | None:
        return self.step_ids.get((execution_id, node_id))

    def load_item(
        self, organization_id: uuid.UUID, execution_id: uuid.UUID, node_id: str, index: int
    ) -> Any:  # noqa: ANN401
        attempts = sorted(a for (e, n, a) in self.steps if e == execution_id and n == node_id)
        row = self.steps[(execution_id, node_id, attempts[-1])]
        return ((row.input or {}).get("items") or [])[index]

    # --- ApprovalStore port (ADR-014) ----------------------------------------------------------

    def wait_step(
        self, organization_id: uuid.UUID, execution_id: uuid.UUID, node_id: str, attempt: int
    ) -> None:
        self.steps[(execution_id, node_id, attempt)].status = StepStatus.WAITING_APPROVAL

    def create_approval_request(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        node_id: str,
        needed: ApprovalNeeded,
        ttl_seconds: int,
    ) -> ApprovalTicket:
        for existing in self.approvals.values():
            if (
                existing.execution_id == execution_id
                and existing.node_id == node_id
                and existing.status is ApprovalStatus.PENDING
            ):
                return ApprovalTicket(
                    request_id=existing.id, expires_in_seconds=existing.ttl_seconds
                )
        row = ApprovalRow(
            id=uuid.uuid4(),
            execution_id=execution_id,
            node_id=node_id,
            requested_action=needed.model_dump(include={"kind", "prompt", "tool", "arguments"}),
            context=needed.context,
            ttl_seconds=ttl_seconds,
            tool_name=needed.tool,
            arguments_digest=needed.arguments_digest,
        )
        self.approvals[row.id] = row
        self.statuses[execution_id] = ExecutionStatus.WAITING_APPROVAL
        return ApprovalTicket(request_id=row.id, expires_in_seconds=ttl_seconds)

    def settle_approval(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        request_id: uuid.UUID,
        *,
        expire: bool,
    ) -> ApprovalSettlement:
        row = self.approvals[request_id]
        if expire and row.status is ApprovalStatus.PENDING:
            row.status = ApprovalStatus.EXPIRED
        if row.status is ApprovalStatus.APPROVED and (
            self.statuses[execution_id] is ExecutionStatus.WAITING_APPROVAL
        ):
            self.statuses[execution_id] = ExecutionStatus.RUNNING
        return ApprovalSettlement(
            status=row.status, decided_by_id=row.decided_by_id, comment=row.comment
        )

    def decide(
        self,
        request_id: uuid.UUID,
        status: ApprovalStatus,
        by: uuid.UUID,
        comment: str | None = None,
    ) -> None:
        """What the API does in the database when a person decides (first decision wins)."""
        row = self.approvals[request_id]
        if row.status is ApprovalStatus.PENDING:
            row.status, row.decided_by_id, row.comment = status, by, comment

    def record_scheduled_execution(
        self,
        request: ScheduledRunRequest,
        execution_id: uuid.UUID,
        scheduled_for: dt.datetime,
        now: dt.datetime,
        dropped: dict[str, Any] | None,
        trace_id: str | None = None,
    ) -> RecordedScheduledRun:
        if execution_id not in self.statuses:
            self.statuses[execution_id] = (
                ExecutionStatus.CANCELLED if dropped else ExecutionStatus.PENDING
            )
        return RecordedScheduledRun(
            execution_id, request.version_id or uuid.uuid4(), self.statuses[execution_id]
        )

    # --- assertions helpers ----------------------------------------------------------------

    def _status(self, execution_id: uuid.UUID) -> ExecutionStatus:
        if execution_id not in self.statuses:
            raise ExecutionNotFoundError(str(execution_id))
        return self.statuses[execution_id]

    def step_statuses(self, execution_id: uuid.UUID) -> dict[str, StepStatus]:
        """The latest attempt's status per node."""
        latest: dict[str, tuple[int, StepStatus]] = {}
        for (exec_id, step_node, attempt), row in self.steps.items():
            if exec_id == execution_id and attempt >= latest.get(step_node, (0, row.status))[0]:
                latest[step_node] = (attempt, row.status)
        return {node_id: status for node_id, (_, status) in latest.items()}

    def attempts(self, execution_id: uuid.UUID, node_id: str) -> int:
        return sum(1 for (e, n, _) in self.steps if e == execution_id and n == node_id)


@dataclass
class Harness:
    client: Client
    store: InMemoryExecutionStore
    registry: NodeRegistry
    task_queue: str
    env: Any = None  # the time-skipping environment, when the test needs to skip time

    def request(
        self,
        definition: dict[str, Any],
        *,
        trigger_input: dict[str, Any] | None = None,
        timeout_seconds: int | None = None,
        connections: tuple[IntegrationConnection, ...] = (),
        execution_id: uuid.UUID | None = None,
    ) -> ExecutionRequest:
        workflow_id, version_id, new_execution_id = self.store.add_version(definition, connections)
        return ExecutionRequest(
            organization_id=ORG,
            execution_id=execution_id or new_execution_id,
            workflow_id=workflow_id,
            workflow_version_id=version_id,
            trigger_input=trigger_input or {},
            timeout_seconds=timeout_seconds,
        )

    async def start(
        self, request: ExecutionRequest, *, execution_timeout: timedelta | None = None
    ) -> WorkflowHandle[Any, Any]:
        outcome = await start_execution(
            self.client, request, task_queue=self.task_queue, execution_timeout=execution_timeout
        )
        assert not outcome.already_started
        return self.client.get_workflow_handle(
            workflow_id_for(request.execution_id), result_type=ExecutionResult
        )

    async def run(self, definition: dict[str, Any], **kwargs: Any) -> tuple[ExecutionRequest, Any]:  # noqa: ANN401
        request = self.request(definition, **kwargs)
        handle = await self.start(request)
        return request, await handle.result()


@asynccontextmanager
async def running_worker(
    client: Client,
    store: InMemoryExecutionStore,
    registry: NodeRegistry,
    tools: ToolRunner | None = None,
    approval_ttl_seconds: int = 86400,
) -> AsyncIterator[Harness]:
    task_queue = f"test-{uuid.uuid4().hex}"
    worker: Worker = build_worker(client, task_queue, store, registry, tools, approval_ttl_seconds)
    async with worker:
        yield Harness(client, store, registry, task_queue)
