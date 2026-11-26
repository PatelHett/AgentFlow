"""A real worker process for the For-Each restart test (ADR-024).

``action.transform`` is overridden: every item appends a line to ``items.log`` (``<item> <pid>``)
and item 2 blocks until the test creates the release file, so the test can kill the worker in the
middle of the loop. Everything else is the production code path.
"""

import asyncio
import os
from pathlib import Path

from agentflow_llm import MockProvider
from worker.__main__ import serve
from worker.config import WorkerSettings
from worker.registry import NodeContext, NodeResult, default_registry

STATE_DIR = Path(os.environ["RESTART_TEST_DIR"])


async def body(ctx: NodeContext) -> NodeResult:
    item = int(ctx.item)
    with (STATE_DIR / "items.log").open("a") as log:
        log.write(f"{item} {os.getpid()}\n")
    if item == 2 and not (STATE_DIR / "release").exists():
        (STATE_DIR / f"blocked-{os.getpid()}").write_text("x")
        while not (STATE_DIR / "release").exists():
            await asyncio.sleep(0.1)
    return NodeResult(output={"n": item})


def main() -> None:
    registry = default_registry(MockProvider)
    registry.register("action.transform", body)
    asyncio.run(serve(WorkerSettings(), registry))


if __name__ == "__main__":
    main()
