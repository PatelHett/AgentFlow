"""ADR-023: the agent executor obtains its provider through the layered resolver (Agent model,
organization default, environment) and records the resolved provider and model on the Step."""

import uuid
from collections.abc import AsyncIterator, Iterable

import pytest
from execution_support import Harness, InMemoryExecutionStore, linear, node, running_worker
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment

from agentflow_llm import (
    Capability,
    MockProvider,
    ModelCapabilities,
    ProviderType,
    RequestedProvider,
    ResolvedProvider,
)
from worker.registry import default_registry
from worker.store import StepStatus

pytestmark = pytest.mark.anyio


class RecordingResolver:
    def __init__(self, provider: MockProvider) -> None:
        self.provider = provider
        self.calls: list[tuple[uuid.UUID, RequestedProvider | None]] = []

    def resolve_llm_provider(
        self,
        organization_id: uuid.UUID,
        requested: RequestedProvider | None = None,
        *,
        needs: Iterable[Capability] = (),
    ) -> ResolvedProvider:
        self.calls.append((organization_id, requested))
        return ResolvedProvider(
            provider=self.provider,
            provider_type=ProviderType.OPENAI_COMPATIBLE,
            provider_name="Groq",
            model=(requested.model if requested else None) or "llama-3.3-70b-versatile",
            capabilities=ModelCapabilities(),
            source="organization",
        )


@pytest.fixture
async def provider() -> MockProvider:
    return MockProvider()


@pytest.fixture
async def resolver(provider: MockProvider) -> RecordingResolver:
    return RecordingResolver(provider)


@pytest.fixture
async def harness(resolver: RecordingResolver) -> AsyncIterator[Harness]:
    def no_environment_provider() -> MockProvider:
        raise AssertionError("the executor must resolve through the resolver, not the factory")

    store = InMemoryExecutionStore()
    async with (
        await WorkflowEnvironment.start_time_skipping(
            data_converter=pydantic_data_converter
        ) as env,
        running_worker(
            env.client, store, default_registry(no_environment_provider, resolver=resolver)
        ) as h,
    ):
        yield h


async def test_the_agent_executor_resolves_its_provider_for_the_executions_organization(
    harness: Harness, provider: MockProvider, resolver: RecordingResolver
) -> None:
    provider.enqueue('{"action": "final", "output": {"summary": "ok"}}')
    definition = linear(
        node("summarize", "agent.llm", {"prompt": "Summarize", "model": "llama-3.1-8b-instant"})
    )

    request, result = await harness.run(definition, trigger_input={})

    assert result.output == {"summarize": {"summary": "ok"}}
    organization_id, requested = resolver.calls[0]
    assert organization_id == request.organization_id
    assert requested == RequestedProvider(provider=None, model="llama-3.1-8b-instant")
    step = harness.store.steps[(request.execution_id, "summarize", 1)]
    assert step.status is StepStatus.COMPLETED
    assert step.details is not None
    assert step.details["llm_provider"] == "Groq"
    assert step.details["llm_model"] == "llama-3.1-8b-instant"
