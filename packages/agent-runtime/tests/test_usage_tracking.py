"""Seam 4: token and cost usage is aggregated across every LLM call of a run."""

from decimal import Decimal
from typing import Any

import pytest
from agent_support import FINAL_OK, CostedProvider, make_agent, tool_call

from agentflow_agents import AgentMaxIterationsError, FakeToolGateway
from agentflow_llm import MockProvider

pytestmark = pytest.mark.anyio


async def noop(arguments: dict[str, Any]) -> dict[str, Any]:
    return {}


async def test_usage_is_summed_over_all_llm_calls_in_a_run() -> None:
    provider = CostedProvider(cost_per_call=Decimal("0.002"))
    provider.enqueue(tool_call("noop"), prompt_tokens=10, completion_tokens=2)
    provider.enqueue(tool_call("noop"), prompt_tokens=20, completion_tokens=3)
    provider.enqueue(FINAL_OK, prompt_tokens=30, completion_tokens=5)
    gateway = FakeToolGateway()
    gateway.register("noop", noop)

    result = await make_agent(provider, gateway=gateway, allowed_tools=["noop"]).run({"text": "x"})

    assert result.usage.llm_calls == 3
    assert result.usage.prompt_tokens == 60
    assert result.usage.completion_tokens == 10
    assert result.usage.total_tokens == 70
    assert result.usage.estimated_cost_usd == Decimal("0.006")


async def test_usage_of_a_failed_run_is_kept_on_the_error_state() -> None:
    provider = CostedProvider(cost_per_call=Decimal("0.001"))
    provider.enqueue(tool_call("noop"), prompt_tokens=7, completion_tokens=1)
    provider.enqueue(tool_call("noop"), prompt_tokens=9, completion_tokens=2)
    gateway = FakeToolGateway()
    gateway.register("noop", noop)
    agent = make_agent(provider, gateway=gateway, allowed_tools=["noop"], max_iterations=2)

    with pytest.raises(AgentMaxIterationsError) as info:
        await agent.run({"text": "x"})

    assert info.value.state is not None
    assert info.value.state.usage.prompt_tokens == 16
    assert info.value.state.usage.completion_tokens == 3
    assert info.value.state.usage.estimated_cost_usd == Decimal("0.002")


async def test_cost_is_unknown_when_a_call_has_no_known_price() -> None:
    provider = CostedProvider(cost_per_call=None)
    provider.enqueue(FINAL_OK, prompt_tokens=4, completion_tokens=1)

    result = await make_agent(provider).run({"text": "x"})

    assert result.usage.total_tokens == 5
    assert result.usage.estimated_cost_usd is None


async def test_llm_calls_carry_the_trace_id_and_their_correlation_ids_are_recorded() -> None:
    provider = CostedProvider(cost_per_call=Decimal("0.001"))
    provider.enqueue(tool_call("noop"), prompt_tokens=1, completion_tokens=1)
    provider.enqueue(FINAL_OK, prompt_tokens=2, completion_tokens=1)
    gateway = FakeToolGateway()
    gateway.register("noop", noop)
    agent = make_agent(provider, gateway=gateway, allowed_tools=["noop"])

    result = await agent.run({"text": "x"}, trace_id="0af7651916cd43dd8448eb211c80319c")

    sent = [r.correlation_id for r in provider.requests]
    assert sent == [
        "0af7651916cd43dd8448eb211c80319c:1",
        "0af7651916cd43dd8448eb211c80319c:2",
    ]
    assert result.usage.correlation_ids == sent


async def test_correlation_ids_are_left_to_the_provider_without_a_trace_id() -> None:
    provider = CostedProvider(cost_per_call=None)
    provider.enqueue(FINAL_OK, prompt_tokens=1, completion_tokens=1)

    result = await make_agent(provider).run({"text": "x"})

    assert provider.requests[0].correlation_id is None
    assert len(result.usage.correlation_ids) == 1


async def test_plain_mock_provider_usage_has_zero_cost() -> None:
    provider = MockProvider()
    provider.enqueue(FINAL_OK, prompt_tokens=3, completion_tokens=3)

    result = await make_agent(provider).run({"text": "x"})

    assert result.usage.estimated_cost_usd == Decimal(0)
    assert result.usage.total_tokens == 6
