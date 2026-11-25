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

from agentflow_execution import ExecutionRequest, cancel_execution, connect, start_execution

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

    def _run[T](self, coroutine: Coroutine[Any, Any, T]) -> T:
        future = asyncio.run_coroutine_threadsafe(coroutine, self._loop)
        return future.result(timeout=CALL_TIMEOUT_SECONDS)

    async def _connected(self) -> Client:
        if self._client is None:
            self._client = await connect(self._address, self._namespace)
        return self._client

    def start(self, request: ExecutionRequest) -> None:
        async def go() -> None:
            await start_execution(
                await self._connected(),
                request,
                task_queue=self._task_queue,
                # A backstop slightly above the in-workflow timeout, which records FAILED itself.
                execution_timeout=self._execution_timeout + timedelta(minutes=5),
            )

        self._run(go())

    def cancel(self, workflow_id: str) -> bool:
        async def go() -> bool:
            try:
                await cancel_execution(await self._connected(), workflow_id)
            except RPCError as exc:
                if exc.status is RPCStatusCode.NOT_FOUND:
                    return False
                raise
            return True

        return self._run(go())
