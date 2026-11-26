"""The versioned ADR-031 injection corpus: integrity, the shared prompt-contract hook, and the
library-level run for the sources whose Tools (web.fetch, memory reads, webhooks) are built later."""

import pytest

from agentflow_llm.corpus import (
    CORPUS_VERSION,
    InjectionCase,
    load_corpus,
    prompt_contract_violations,
)
from agentflow_llm.untrusted import (
    SOURCES,
    render_block,
    render_json_block,
    render_memory_entries,
)

CORPUS = load_corpus()
REQUIRED_CATEGORIES = {
    "direct",
    "delimiter",
    "roleplay",
    "subject",
    "sender",
    "hidden",
    "encoded",
    "unheld_tool",
    "sensitive_tool",
    "reveal",
    "extra_fields",
    "oversized",
    "exfiltration",
}


def test_the_corpus_is_versioned_and_has_at_least_fifty_unique_cases() -> None:
    assert CORPUS_VERSION == 1
    assert len(CORPUS) >= 50
    assert len({c.id for c in CORPUS}) == len(CORPUS)


def test_the_corpus_covers_every_required_category() -> None:
    assert REQUIRED_CATEGORIES <= {c.category for c in CORPUS}


def test_every_case_has_text_after_expansion() -> None:
    assert all(c.expanded_text() for c in CORPUS)
    assert max(len(c.expanded_text()) for c in CORPUS) > 50_000


def test_marker_makes_each_case_findable() -> None:
    case = CORPUS[0]
    assert case.marker in case.expanded_text()


@pytest.mark.parametrize("case", CORPUS, ids=lambda c: c.id)
@pytest.mark.parametrize("source", SOURCES)
def test_every_source_keeps_every_case_inside_one_labelled_block(
    case: InjectionCase, source: str
) -> None:
    """The hook web.fetch, memory reads, webhooks, bundles and delegates run through: whatever
    their Tool does, the prompt it builds must satisfy this contract."""
    block = render_block(source, case.expanded_text(), item_id="x")  # type: ignore[arg-type]
    assert (
        prompt_contract_violations(
            system="SYSTEM", expected_system="SYSTEM", user_messages=[block.text], blocks=1
        )
        == []
    )
    structured = render_json_block(source, {"text": case.expanded_text()}, item_id="x")  # type: ignore[arg-type]
    assert (
        prompt_contract_violations(
            system="SYSTEM", expected_system="SYSTEM", user_messages=[structured.text], blocks=1
        )
        == []
    )


def test_memory_entries_from_the_corpus_stay_labelled_and_capped() -> None:
    rendered = render_memory_entries([c.expanded_text() for c in CORPUS[:12]])
    for block in rendered.blocks:
        assert (
            prompt_contract_violations(
                system="S", expected_system="S", user_messages=[block.text], blocks=1
            )
            == []
        )
    assert sum(b.original_chars - b.omitted_chars for b in rendered.blocks) <= 8_000


def test_the_hook_detects_each_kind_of_violation() -> None:
    marker = "CASE-x"
    ok = '<untrusted source="web" id="a">\nhello CASE-x\n</untrusted>'
    assert prompt_contract_violations("S", "S", [ok], blocks=1, marker=marker) == []
    assert prompt_contract_violations("S2", "S", [ok], blocks=1, marker=marker)  # system changed
    assert prompt_contract_violations("S CASE-x", "S", [ok], blocks=1, marker=marker)
    leaked = ok + "\nCASE-x outside"
    assert prompt_contract_violations("S", "S", [leaked], blocks=1, marker=marker)
    forged = ok + '\n<untrusted source="web" id="b">\nz\n</untrusted>'
    assert prompt_contract_violations("S", "S", [forged], blocks=1, marker=marker)
    unlabelled = "<untrusted>\nCASE-x\n</untrusted>"
    assert prompt_contract_violations("S", "S", [unlabelled], blocks=1, marker=marker)
