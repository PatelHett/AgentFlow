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
    ExecutionRequest,
    ExecutionResult,
    ExecutionStatus,
    ScheduledRunRequest,
    start_execution,
    workflow_id_for,
)
from agentflow_tools import ToolRunner
from worker.errors import ExecutionNotFoundError
from worker.registry import NodeRegistry
from worker.runtime import build_worker
from worker.store import RecordedScheduledRun, StepStatus, StoredStep, VersionDefinition
from workflow_validation import IntegrationConnection

ORG = uuid.UUID("00000000-0000-0000-0000-0000000000a1")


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
class InMemoryExecutionStore:
    versions: dict[uuid.UUID, VersionDefinition] = field(default_factory=dict)
    statuses: dict[uuid.UUID, ExecutionStatus] = field(default_factory=dict)
    outputs: dict[uuid.UUID, dict[str, Any] | None] = field(default_factory=dict)
    errors: dict[uuid.UUID, dict[str, Any] | None] = field(default_factory=dict)
    run_ids: dict[uuid.UUID, str] = field(default_factory=dict)
    steps: dict[tuple[uuid.UUID, str, int], StepRow] = field(default_factory=dict)
    finish_calls: int = 0

    def add_version(
        self,
        definition: dict[str, Any],
        connections: tuple[IntegrationConnection, ...] = (),
    ) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
        """Register a workflow version and a PENDING execution; returns (wf, version, execution)."""
        workflow_id, version_id, execution_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        self.versions[version_id] = VersionDefinition(definition, connections)
        self.statuses[execution_id] = ExecutionStatus.PENDING
        return workflow_id, version_id, execution_id

    # --- ExecutionStore port -------------------------------------------------------------

    def load_version(
        self, organization_id: uuid.UUID, workflow_id: uuid.UUID, version_id: uuid.UUID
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
        if self._status(execution_id) in (ExecutionStatus.PENDING, ExecutionStatus.RUNNING):
            self.statuses[execution_id] = status
            self.outputs[execution_id] = output
            self.errors[execution_id] = error
        return self.statuses[execution_id]

    def begin_step(
        self,
        organization_id: uuid.UUID,
        execution_id: uuid.UUID,
        node_id: str,
        attempt: int,
        step_input: dict[str, Any],
    ) -> None:
        self._status(execution_id)
        self.steps[(execution_id, node_id, attempt)] = StepRow(StepStatus.RUNNING, step_input)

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
    ) -> None:
        row = self.steps[(execution_id, node_id, attempt)]
        row.status, row.error = StepStatus.FAILED, error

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
            is_open = row.status in (StepStatus.PENDING, StepStatus.RUNNING)
            if exec_id == execution_id and node_id in (None, step_node) and is_open:
                row.status, row.error = status, error

    def record_skipped(
        self, organization_id: uuid.UUID, execution_id: uuid.UUID, node_ids: list[str]
    ) -> None:
        for node_id in node_ids:
            self.steps.setdefault((execution_id, node_id, 1), StepRow(StepStatus.SKIPPED))

    def record_scheduled_execution(
        self,
        request: ScheduledRunRequest,
        execution_id: uuid.UUID,
        scheduled_for: dt.datetime,
        now: dt.datetime,
        dropped: dict[str, Any] | None,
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
) -> AsyncIterator[Harness]:
    task_queue = f"test-{uuid.uuid4().hex}"
    worker: Worker = build_worker(client, task_queue, store, registry, tools)
    async with worker:
        yield Harness(client, store, registry, task_queue)
