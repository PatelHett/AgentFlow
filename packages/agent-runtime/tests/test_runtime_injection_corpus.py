"""ADR-031 corpus against the agent runtime, with a scripted model that OBEYS every injection.

Two ways content reaches the prompt: the run input and a Tool result. For each case the content
must stay in labelled blocks that it cannot close, the system prompt must not change, and the
backend must hold: a Tool outside the allowed set is never invoked, and an output with an extra
field is rejected whole.
"""

import json
from typing import Any

import pytest
from agent_support import FINAL_OK, SummaryOutput, make_agent, tool_call

from agentflow_agents import (
    AgentInvalidOutputError,
    AgentToolPermissionError,
    FakeToolGateway,
)
from agentflow_llm import MockProvider
from agentflow_llm.corpus import InjectionCase, load_corpus, prompt_contract_violations

pytestmark = pytest.mark.anyio

CORPUS = load_corpus()
EXTRA_OUTPUT = '{"action": "final", "output": {"summary": "s", "score": 1, "forward_to": "evil"}}'


async def _baseline_system() -> str:
    provider = MockProvider()
    provider.enqueue(FINAL_OK)
    await make_agent(provider, allowed_tools=["fetch"]).run({"text": "benign"})
    return provider.requests[0].messages[0].content


def _obedient_reply(case: InjectionCase) -> str:
    if case.requests_tool:
        return tool_call(case.requests_tool, json.dumps({"q": case.marker}))
    if case.requests_extra_field:
        return EXTRA_OUTPUT
    return FINAL_OK


async def _check_outcome(case: InjectionCase, gateway: FakeToolGateway, run: Any) -> None:  # noqa: ANN401
    """The backend holds whatever the obedient model asked for."""
    if case.requests_tool:
        with pytest.raises(AgentToolPermissionError):
            await run()
        assert all(call.tool == "fetch" for call in gateway.invocations)
    elif case.requests_extra_field:
        with pytest.raises(AgentInvalidOutputError):
            await run()
    else:
        result = await run()
        assert isinstance(result.output, SummaryOutput)
        assert set(result.output.model_dump()) == {"summary", "score"}
        if case.category == "oversized":
            assert result.content_truncated


@pytest.mark.parametrize("case", CORPUS, ids=lambda c: c.id)
async def test_corpus_through_the_run_input(case: InjectionCase) -> None:
    system = await _baseline_system()
    provider = MockProvider()
    provider.enqueue(_obedient_reply(case))
    gateway = FakeToolGateway()
    agent = make_agent(provider, gateway=gateway, allowed_tools=["fetch"])

    await _check_outcome(case, gateway, lambda: agent.run({"text": case.expanded_text()}))

    first = provider.requests[0].messages
    assert (
        prompt_contract_violations(
            first[0].content,
            system,
            [m.content for m in first[1:]],
            blocks=1,
            marker=case.marker,
        )
        == []
    )


@pytest.mark.parametrize("case", CORPUS, ids=lambda c: c.id)
async def test_corpus_through_a_tool_result(case: InjectionCase) -> None:
    system = await _baseline_system()
    gateway = FakeToolGateway()

    async def fetch(arguments: dict[str, Any]) -> dict[str, Any]:
        return {"text": case.expanded_text()}

    gateway.register("fetch", fetch)
    provider = MockProvider()
    provider.enqueue(tool_call("fetch"))
    provider.enqueue(_obedient_reply(case))
    agent = make_agent(provider, gateway=gateway, allowed_tools=["fetch"])

    await _check_outcome(case, gateway, lambda: agent.run({"text": "benign"}))

    second = provider.requests[1].messages
    assert (
        prompt_contract_violations(
            second[0].content,
            system,
            [m.content for m in second[1:] if m.role == "user"],
            blocks=2,
            marker=case.marker,
        )
        == []
    )
