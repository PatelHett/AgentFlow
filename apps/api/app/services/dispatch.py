"""The Temporal-backed ExecutionDispatcher: a plain client, never workflow or activity code.

FastAPI endpoints here are synchronous, so the (asyncio) Temporal client lives on a small
dedicated event-loop thread and is called through ``run_coroutine_threadsafe``.
"""

import asyncio
import threading
from collections.abc import Coroutine
from datetime import timedelta
from typing import Any

from temporalio.client import Client
from temporalio.service import RPCError, RPCStatusCode

from agentflow_execution import (
    ExecutionRequest,
    ScheduleDefinition,
    ScheduleNotFoundError,
    SignalMessage,
    WorkflowOutcome,
    cancel_execution,
    connect,
    create_schedule,
    delete_schedule,
    describe_schedule,
    list_schedule_ids,
    set_schedule_paused,
    signal_execution,
    start_execution,
    update_schedule,
    workflow_outcome,
)
from app.services.schedules import RemoteSchedule

CALL_TIMEOUT_SECONDS = 15.0


class TemporalExecutionDispatcher:
    def __init__(
        self, address: str, namespace: str, task_queue: str, execution_timeout_seconds: int
    ) -> None:
        self._address = address
        self._namespace = namespace
        self._task_queue = task_queue
        self._execution_timeout = timedelta(seconds=execution_timeout_seconds)
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        self._client: Client | None = None

    def run_call[T](self, coroutine: Coroutine[Any, Any, T]) -> T:
        future = asyncio.run_coroutine_threadsafe(coroutine, self._loop)
        return future.result(timeout=CALL_TIMEOUT_SECONDS)

    async def connected(self) -> Client:
        if self._client is None:
            self._client = await connect(self._address, self._namespace)
        return self._client

    def start(self, request: ExecutionRequest) -> None:
        async def go() -> None:
            await start_execution(
                await self.connected(),
                request,
                task_queue=self._task_queue,
                # A backstop slightly above the in-workflow timeout, which records FAILED itself.
                execution_timeout=self._execution_timeout + timedelta(minutes=5),
            )

        self.run_call(go())

    def is_started(self, workflow_id: str) -> bool:
        """Whether Temporal knows the workflow id (describe); False only on NOT_FOUND."""

        async def go() -> bool:
            try:
                await (await self.connected()).get_workflow_handle(workflow_id).describe()
            except RPCError as exc:
                if exc.status is RPCStatusCode.NOT_FOUND:
                    return False
                raise
            return True

        return self.run_call(go())

    def workflow_outcome(self, workflow_id: str) -> WorkflowOutcome:
        async def go() -> WorkflowOutcome:
            return await workflow_outcome(await self.connected(), workflow_id)

        return self.run_call(go())

    def cancel(self, workflow_id: str) -> bool:
        async def go() -> bool:
            try:
                await cancel_execution(await self.connected(), workflow_id)
            except RPCError as exc:
                if exc.status is RPCStatusCode.NOT_FOUND:
                    return False
                raise
            return True

        return self.run_call(go())

    def signal(self, workflow_id: str, message: SignalMessage) -> None:
        async def go() -> None:
            await signal_execution(await self.connected(), workflow_id, message)

        self.run_call(go())


class TemporalScheduleBackend:
    """The Temporal-backed ScheduleBackend: creates, edits, pauses, deletes Temporal Schedules."""

    def __init__(self, address: str, namespace: str, task_queue: str) -> None:
        self._dispatcher = TemporalExecutionDispatcher(address, namespace, task_queue, 1)
        self._task_queue = task_queue

    def create(self, definition: ScheduleDefinition) -> None:
        async def go() -> None:
            await create_schedule(
                await self._dispatcher.connected(), definition, task_queue=self._task_queue
            )

        self._dispatcher.run_call(go())

    def update(self, definition: ScheduleDefinition) -> None:
        async def go() -> None:
            await update_schedule(
                await self._dispatcher.connected(), definition, task_queue=self._task_queue
            )

        self._dispatcher.run_call(go())

    def set_paused(self, temporal_schedule_id: str, *, paused: bool) -> None:
        async def go() -> None:
            await set_schedule_paused(
                await self._dispatcher.connected(), temporal_schedule_id, paused=paused
            )

        self._dispatcher.run_call(go())

    def delete(self, temporal_schedule_id: str) -> None:
        async def go() -> None:
            await delete_schedule(await self._dispatcher.connected(), temporal_schedule_id)

        self._dispatcher.run_call(go())

    def describe(self, temporal_schedule_id: str) -> RemoteSchedule | None:
        async def go() -> RemoteSchedule | None:
            try:
                info = await describe_schedule(
                    await self._dispatcher.connected(), temporal_schedule_id
                )
            except ScheduleNotFoundError:
                return None
            return RemoteSchedule(info.request, info.paused)

        return self._dispatcher.run_call(go())

    def list_ids(self, prefix: str) -> list[str]:
        async def go() -> list[str]:
            return await list_schedule_ids(await self._dispatcher.connected(), prefix)

        return self._dispatcher.run_call(go())
