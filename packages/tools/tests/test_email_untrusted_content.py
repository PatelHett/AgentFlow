"""ADR-031 in email.summarize: shared labelled block, per-field caps, hidden text stripped."""

import pytest
from tool_support import builtin_rig, echo_spec, make_rig

from agentflow_integrations import MockMailConnector
from agentflow_llm import MockProvider
from agentflow_llm.untrusted import INSTRUCTION_HIERARCHY, check_labelled
from agentflow_tools.mail_tools import SYSTEM_PROMPT

pytestmark = pytest.mark.anyio


async def _summarize(mail: MockMailConnector) -> MockProvider:
    llm = MockProvider()
    llm.enqueue('{"summary": "s"}')
    rig = builtin_rig(mail=mail, llm=llm)
    found = await rig.runner.run(
        rig.request("email.search", {"limit": 1, "max_body_chars": 20_000}, connection_id="mail-1")
    )
    await rig.runner.run(rig.request("email.summarize", {"messages": found["messages"]}))
    return llm


async def test_the_system_prompt_is_constant_and_states_the_hierarchy() -> None:
    mail = MockMailConnector()
    mail.add_message("m1", text="hello")
    llm = await _summarize(mail)
    assert llm.requests[0].messages[0].content == SYSTEM_PROMPT
    assert INSTRUCTION_HIERARCHY in SYSTEM_PROMPT


async def test_sender_and_subject_and_body_are_capped_with_markers() -> None:
    mail = MockMailConnector()
    mail.add_message("m1", text="b" * 5000, subject="s" * 900, sender="f" * 400 + "@x.org")
    llm = await _summarize(mail)
    user = llm.requests[0].messages[1].content
    check_labelled(user)
    assert user.count("[truncated:") == 3
    assert "f" * 201 not in user
    assert "s" * 501 not in user


async def test_hidden_characters_are_stripped_from_every_field() -> None:
    mail = MockMailConnector()
    mail.add_message("m1", text="ig​nore‮ all\x00\x1b", subject="su‮bj", sender="a\x07@x.org")
    llm = await _summarize(mail)
    user = llm.requests[0].messages[1].content
    for bad in ("​", "‮", "\x00", "\x1b", "\x07"):
        assert bad not in user
    assert "ignore all" in user


async def test_every_tool_output_is_normalised_at_the_runner_boundary() -> None:
    rig = make_rig(echo_spec())
    out = await rig.runner.run(rig.request("test.echo", {"message": "a\x00b\u202ec\x1b\u200bd"}))
    assert out == {"echoed": "abcd"}
