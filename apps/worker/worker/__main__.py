"""Worker container entrypoint: connect to Temporal and Postgres, then poll for executions."""

import asyncio
import logging
import signal

from sqlalchemy import create_engine

from agentflow_execution import connect
from agentflow_llm import LLMProvider, OpenAIProvider, OpenAISettings
from worker.config import WorkerSettings
from worker.connectivity import wait_for_tcp
from worker.postgres_store import PostgresExecutionStore
from worker.registry import NodeRegistry, default_registry
from worker.runtime import build_worker

logger = logging.getLogger("agentflow.worker")


def openai_provider() -> LLMProvider:
    return OpenAIProvider(OpenAISettings())


async def serve(settings: WorkerSettings, registry: NodeRegistry) -> None:
    """Run until SIGTERM/SIGINT. Safe to kill at any time: Temporal resumes the executions."""
    if not settings.database_url:
        raise SystemExit("AGENTFLOW_DATABASE_URL is not set")
    store = PostgresExecutionStore(create_engine(settings.database_url, pool_pre_ping=True))
    client = await connect(settings.temporal_address, settings.temporal_namespace)
    worker = build_worker(client, settings.task_queue, store, registry)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    async with worker:
        logger.info(
            "worker polling task queue %s on %s", settings.task_queue, settings.temporal_address
        )
        await stop.wait()
    logger.info("worker stopped")


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = WorkerSettings()
    wait_for_tcp(settings.temporal_address, timeout_seconds=60.0)
    asyncio.run(serve(settings, default_registry(openai_provider)))


if __name__ == "__main__":
    main()
