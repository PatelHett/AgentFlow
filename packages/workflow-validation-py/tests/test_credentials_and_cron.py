"""Connection requirements/providers, strict cron digits, never-firing dates, bad tool schemas."""

from typing import Any

import pytest

from workflow_validation import IntegrationConnection, ToolInfo, ValidationContext, validate


def _node(node_id: str, type_: str, category: str, config: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": node_id,
        "type": type_,
        "category": category,
        "config": config,
        "inputs": [],
        "outputs": [],
        "metadata": {"label": node_id, "description": None, "position": {"x": 0, "y": 0}},
        "execution": {"timeout_seconds": None, "max_attempts": 1, "retry_backoff_seconds": 0},
    }


def _llm(config: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "nodes": [
            _node("start", "trigger.manual", "trigger", {}),
            _node("ask", "agent.llm", "agent", {"prompt": "hi", **config}),
        ],
        "edges": [{"id": "e1", "source": "start", "target": "ask", "source_handle": None}],
    }


def _summary(definition: dict[str, Any], context: ValidationContext) -> list[tuple[str, str, str]]:
    report = validate(definition, context)
    # agent.llm carries these connection cases; its ADR-019 deprecation warning is tested elsewhere
    return [
        (i.code.value, i.severity.value, i.node_id or "")
        for i in report.issues
        if i.code.value != "DEPRECATED_NODE"
    ]


REQUIRING = {"agent.llm": ("openai",)}


def test_node_type_that_requires_a_connection_reports_a_missing_connection_id() -> None:
    context = ValidationContext(node_connection_providers=REQUIRING)

    assert _summary(_llm({}), context) == [("MISSING_CREDENTIALS", "error", "ask")]


def test_node_type_without_a_requirement_still_needs_no_connection() -> None:
    assert _summary(_llm({}), ValidationContext()) == []


def test_connection_of_the_wrong_provider_is_rejected() -> None:
    connection = IntegrationConnection(
        id="c1", provider="slack", permissions=frozenset({"llm.invoke"})
    )
    context = ValidationContext(connections=(connection,), node_connection_providers=REQUIRING)

    assert _summary(_llm({"connection_id": "c1"}), context) == [
        ("MISSING_CREDENTIALS", "error", "ask")
    ]


def test_connection_of_the_right_provider_is_accepted() -> None:
    connection = IntegrationConnection(
        id="c1", provider="openai", permissions=frozenset({"llm.invoke"})
    )
    context = ValidationContext(connections=(connection,), node_connection_providers=REQUIRING)

    assert _summary(_llm({"connection_id": "c1"}), context) == []


def _schedule(cron: str) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "nodes": [_node("start", "trigger.schedule", "trigger", {"cron": cron})],
        "edges": [],
    }


def test_unicode_digits_are_not_valid_cron_numbers() -> None:
    codes = _summary(_schedule("٠ ٠ * * *"), ValidationContext())

    assert codes == [("INVALID_TRIGGER_CONFIG", "error", "start")]


@pytest.mark.parametrize("cron", ["0 0 31 2 *", "0 0 30 2 *", "0 0 31 4,6,9,11 *"])
def test_dates_that_never_occur_are_a_warning(cron: str) -> None:
    assert _summary(_schedule(cron), ValidationContext()) == [
        ("INVALID_TRIGGER_CONFIG", "warning", "start")
    ]


@pytest.mark.parametrize("cron", ["0 0 29 2 *", "0 0 31 1,4 *", "0 0 31 2 1", "0 0 */5 * *"])
def test_dates_that_can_occur_are_clean(cron: str) -> None:
    assert _summary(_schedule(cron), ValidationContext()) == []


def test_a_malformed_registry_schema_is_an_issue_not_an_exception() -> None:
    tool = ToolInfo(name="bad.tool", input_schema={"type": "not-a-type"})
    definition = {
        "schema_version": "1.0",
        "nodes": [
            _node("start", "trigger.manual", "trigger", {}),
            _node("call", "action.tool", "action", {"tool": "bad.tool", "arguments": {}}),
        ],
        "edges": [{"id": "e1", "source": "start", "target": "call", "source_handle": None}],
    }

    report = validate(definition, ValidationContext(tools=(tool,)))

    assert [(i.code.value, i.node_id) for i in report.issues] == [("INVALID_TOOL_SCHEMA", "call")]
