"""OPT-IN evaluation against a real model. Not part of CI; never imported by tests.

    AGENTFLOW_OPENAI_API_KEY=... uv run python \
        packages/workflow-generator/scripts/evaluate_real_model.py

It sends the dataset's requests (not the scripted mock answers) to the configured model, so it
costs money and its scores vary between runs. Adversarial mock-only cases are skipped.
"""

import asyncio
import sys

from agentflow_llm import OpenAIProvider, OpenAISettings
from workflow_generator.evaluation import DATASET, evaluate


async def main() -> int:
    settings = OpenAISettings()
    if settings.openai_api_key is None:
        print("AGENTFLOW_OPENAI_API_KEY is not set; refusing to run (this calls a real model).")
        return 2
    provider = OpenAIProvider(settings)
    report = await evaluate(DATASET, lambda _case: provider, include_adversarial=False)
    print(report.render())
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
