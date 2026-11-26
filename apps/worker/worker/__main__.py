"""Worker container entrypoint: connect to Temporal and Postgres, then poll for executions."""

import asyncio
import logging
import signal
from datetime import timedelta

from sqlalchemy import Engine, create_engine

from agentflow_execution import connect
from agentflow_execution.json_logging import configure_logging
from agentflow_tools import ToolRunner
from worker.agent_versions import PostgresAgentVersionLoader
from worker.config import WorkerSettings, load_worker_settings
from worker.connectivity import wait_for_tcp
from worker.memory_store import PostgresMemoryStore, sweep_forever
from worker.llm_wiring import build_llm_resolver, environment_provider
from worker.postgres_store import PostgresExecutionStore
from worker.reconcile import reconcile_forever
from worker.registry import NodeRegistry, default_registry
from worker.runtime import build_worker
from worker.tool_wiring import build_tool_runner

logger = logging.getLogger("agentflow.worker")


async def serve(
    settings: WorkerSettings,
    registry: NodeRegistry,
    tools: ToolRunner | None = None,
    engine: Engine | None = None,
) -> None:
    """Run until SIGTERM/SIGINT. Safe to kill at any time: Temporal resumes the executions."""
    if not settings.database_url:
        raise SystemExit("AGENTFLOW_DATABASE_URL is not set")
    db_engine = engine or create_engine(settings.database_url, pool_pre_ping=True)
    store = PostgresExecutionStore(db_engine)
    client = await connect(settings.temporal_address, settings.temporal_namespace)
    worker = build_worker(
        client, settings.task_queue, store, registry, tools, settings.approval_ttl_seconds
    )
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    reconciler = asyncio.create_task(
        reconcile_forever(
            store,
            client,
            interval_seconds=settings.reconcile_interval_seconds,
            grace=timedelta(seconds=settings.reconcile_grace_seconds),
        )
    )
    sweeper = asyncio.create_task(
        sweep_forever(PostgresMemoryStore(db_engine))  # ADR-026 expiry sweep
    )
    async with worker:
        logger.info(
            "worker polling task queue %s on %s", settings.task_queue, settings.temporal_address
        )
        await stop.wait()
    reconciler.cancel()
    sweeper.cancel()
    logger.info("worker stopped")


def main() -> None:
    settings = load_worker_settings()
    if settings.json_logs_active:
        configure_logging(
            service="agentflow-worker",
            level=settings.log_level,
            secrets=settings.known_secrets(),
        )
    else:
        logging.basicConfig(level=logging.INFO)
    if not settings.database_url:
        raise SystemExit("AGENTFLOW_DATABASE_URL is not set")
    wait_for_tcp(settings.temporal_address, timeout_seconds=60.0)
    engine = create_engine(settings.database_url, pool_pre_ping=True)
    tools = build_tool_runner(engine, settings, environment_provider)
    registry = default_registry(
        environment_provider,
        tools,
        PostgresAgentVersionLoader(engine),
        resolver=build_llm_resolver(engine, settings),
    )
    asyncio.run(serve(settings, registry, tools, engine))


if __name__ == "__main__":
    main()
