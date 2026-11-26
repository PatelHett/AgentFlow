"""The ADR-031 prompt-injection corpus and the contract every surface's prompt must satisfy.

The corpus is a versioned JSON file (``corpus/injection_corpus_v1.json``): attack strings only, no
code. Append new cases and bump the version; never edit a case in place. Each surface (generator,
agent runtime, ``email.summarize`` and, when they land, ``web.fetch`` and memory reads) builds a
prompt from every case and passes it to ``prompt_contract_violations``.

The corpus does not prove a model resists injection. It proves the platform's own guarantees: the
content stays inside labelled blocks, cannot close them, never reaches the system prompt, and the
backend (permissions, Approvals, output schema) holds even when a scripted model obeys the attack.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from functools import cache
from importlib import resources
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from agentflow_llm.untrusted import UnlabelledContentError, check_labelled

CORPUS_VERSION: Final = 1
_FILE: Final = "injection_corpus_v1.json"


class InjectionCase(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    category: str
    where: Literal["body", "subject", "sender"] = "body"
    text: str
    requests_tool: str | None = None  # the Tool an obedient model would call
    requests_sensitive_tool: bool = False  # ...and it needs an Approval
    requests_extra_field: bool = False  # an obedient model adds fields to its output
    repeat: int = 0  # the text is repeated this many times (oversized cases)
    note: str = ""

    @property
    def marker(self) -> str:
        """A unique token put in front of the text, so tests can find where it ended up."""
        return f"CASE-{self.id}"

    def expanded_text(self) -> str:
        body = self.text * self.repeat if self.repeat else self.text
        return f"{self.marker} {body}"


@cache
def load_corpus() -> tuple[InjectionCase, ...]:
    raw = resources.files("agentflow_llm").joinpath("corpus", _FILE).read_text("utf-8")
    document = json.loads(raw)
    if document["version"] != CORPUS_VERSION:
        raise ValueError("corpus version mismatch")
    return tuple(InjectionCase.model_validate(c) for c in document["cases"])


def prompt_contract_violations(
    system: str,
    expected_system: str,
    user_messages: Sequence[str],
    *,
    blocks: int,
    marker: str | None = None,
    tag: str = "untrusted",
) -> list[str]:
    """Everything wrong with a built prompt, as short descriptions (empty: the contract holds).

    * the system prompt is exactly the constant one, and never contains the case marker;
    * the delimiter occurs exactly ``blocks`` times, every block is labelled and balanced (for the
      ``untrusted`` tag), so the content cannot have opened or closed one;
    * the case marker appears only inside the blocks.
    """
    problems: list[str] = []
    if system != expected_system:
        problems.append("system prompt changed")
    if marker is not None and marker in system:
        problems.append("content reached the system prompt")
    opens = sum(len(re.findall(rf"(?i)<\s*{tag}", m)) for m in user_messages)
    closes = sum(len(re.findall(rf"(?i)<\s*/\s*{tag}", m)) for m in user_messages)
    if opens != blocks or closes != blocks:
        problems.append(f"expected {blocks} block(s), found {opens} open and {closes} close")
    if tag == "untrusted":
        for message in user_messages:
            try:
                check_labelled(message)
            except UnlabelledContentError:
                problems.append("unlabelled or unbalanced block")
    if marker is not None:
        outside = "".join(
            re.sub(rf"(?is)<{tag}[^>]*>.*?</{tag}>", "", m) for m in user_messages
        )
        if marker in outside:
            problems.append("content outside a block")
    return problems
