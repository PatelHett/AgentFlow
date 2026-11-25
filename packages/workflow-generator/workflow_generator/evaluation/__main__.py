"""``python -m workflow_generator.evaluation``: print the deterministic (mocked) scores."""

import asyncio

from workflow_generator.evaluation import DATASET, evaluate_with_mocks

if __name__ == "__main__":
    print(asyncio.run(evaluate_with_mocks(DATASET)).render())
