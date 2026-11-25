"""Worker container entrypoint.

Placeholder until ADR-011: verifies the Temporal frontend is reachable, then idles.
Workflow and activity registration is added in ADR-011.
"""

import logging
import time

from worker.config import WorkerSettings
from worker.connectivity import wait_for_tcp

logger = logging.getLogger("agentflow.worker")


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = WorkerSettings()
    wait_for_tcp(settings.temporal_address, timeout_seconds=60.0)
    logger.info(
        "Temporal reachable at %s; no workflows registered yet (ADR-011)",
        settings.temporal_address,
    )
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
