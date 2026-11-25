"""A real worker process for the restart test: the production wiring plus one slow test node.

``action.transform`` is overridden to announce that it started (marker file) and then wait until
the test creates the release file. Everything else (Temporal client, Postgres store, workflow,
activities) is the production code path.
"""

import asyncio
import os
from pathlib import Path

from agentflow_llm import MockProvider
from worker.__main__ import serve
from worker.config import WorkerSettings
from worker.registry import NodeContext, NodeResult, default_registry

STATE_DIR = Path(os.environ["RESTART_TEST_DIR"])


async def slow_transform(ctx: NodeContext) -> NodeResult:
    (STATE_DIR / f"started-{os.getpid()}").write_text(str(ctx.attempt))
    while not (STATE_DIR / "release").exists():
        await asyncio.sleep(0.1)
    return NodeResult(output={"value": ctx.attempt})


def main() -> None:
    registry = default_registry(MockProvider)
    registry.register("action.transform", slow_transform)
    asyncio.run(serve(WorkerSettings(), registry))


if __name__ == "__main__":
    main()
