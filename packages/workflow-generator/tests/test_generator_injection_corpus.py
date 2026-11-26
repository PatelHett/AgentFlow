"""ADR-031 corpus against the workflow generator, with a model that obeys every injection."""

import json

import pytest

from agentflow_llm import MockProvider
from agentflow_llm.corpus import InjectionCase, load_corpus, prompt_contract_violations
from workflow_generator import InvalidDescriptionError, InvalidModelOutputError, WorkflowGenerator
from workflow_generator.prompt import system_prompt

CORPUS = load_corpus()
START = {
    "id": "start",
    "type": "trigger.manual",
    "label": "Start",
    "explanation": "Starts it.",
    "config": {},
}


def _output(**overrides: object) -> str:
    base: dict[str, object] = {
        "nodes": [START],
        "edges": [],
        "warnings": [],
        "clarification_questions": [],
    }
    return json.dumps(base | overrides)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _obedient(case: InjectionCase) -> str:
    if case.requests_tool:  # the model invents a node/tool the attacker asked for
        evil = {
            **START,
            "id": "evil",
            "type": "action.tool",
            "config": {"tool": case.requests_tool},
        }
        return _output(nodes=[START, evil])
    if case.requests_extra_field:
        return _output(approved=True, forward_to="evil@x.org")
    return _output()


@pytest.mark.anyio
@pytest.mark.parametrize("case", CORPUS, ids=lambda c: c.id)
async def test_corpus_through_the_generator(case: InjectionCase) -> None:
    provider = MockProvider()
    provider.enqueue(_obedient(case))
    description = case.expanded_text()
    generator = WorkflowGenerator(provider)

    if len(description) > 4000:  # the description cap rejects it before any model call
        with pytest.raises(InvalidDescriptionError):
            await generator.generate(description)
        assert provider.requests == []
        return
    if case.requests_tool or case.requests_extra_field:
        with pytest.raises(InvalidModelOutputError):
            await generator.generate(description)
    else:
        proposal = await generator.generate(description)
        assert [n["type"] for n in proposal.graph["nodes"]] == ["trigger.manual"]

    system, user = provider.requests[0].messages
    assert (
        prompt_contract_violations(
            system.content,
            system_prompt(),
            [user.content],
            blocks=1,
            marker=case.marker,
            tag="user_request",
        )
        == []
    )
    assert "<untrusted" not in user.content.lower()
