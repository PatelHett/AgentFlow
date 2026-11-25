"""Seam 1: `action.tool` rules (ADR-012) through the public validate() interface."""

from typing import Any

from workflow_validation import IntegrationConnection, ToolInfo, ValidationContext, validate

SEARCH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 5},
        "include_body": {"type": "boolean"},
    },
    "additionalProperties": False,
}
SUMMARIZE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"messages": {"type": "array"}},
    "required": ["messages"],
    "additionalProperties": False,
}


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


def _workflow(
    tool: str, arguments: dict[str, Any], connection_id: str | None = None
) -> dict[str, Any]:
    config: dict[str, Any] = {"tool": tool, "arguments": arguments}
    if connection_id is not None:
        config["connection_id"] = connection_id
    return {
        "schema_version": "1.0",
        "nodes": [
            _node("start", "trigger.manual", "trigger", {}),
            _node("call", "action.tool", "action", config),
        ],
        "edges": [{"id": "e1", "source": "start", "target": "call", "source_handle": None}],
    }


def _context(*, granted: bool = True, with_connection: bool = True) -> ValidationContext:
    tools = (
        ToolInfo(
            name="email.search",
            input_schema=SEARCH_SCHEMA,
            granted=granted,
            connection_providers=("gmail", "mock"),
        ),
        ToolInfo(name="email.summarize", input_schema=SUMMARIZE_SCHEMA),
    )
    connections = (
        (IntegrationConnection(id="mail-1", provider="gmail"),)
        + (IntegrationConnection(id="crm-1", provider="crm"),)
        if with_connection
        else ()
    )
    return ValidationContext(connections=connections, tools=tools)


def _codes(report: Any) -> list[tuple[str, str | None]]:  # noqa: ANN401
    return [(i.code.value, i.node_id) for i in report.issues]


def test_a_known_granted_tool_with_valid_arguments_and_connection_is_valid() -> None:
    report = validate(_workflow("email.search", {"limit": 5}, "mail-1"), _context())

    assert report.valid, report.issues


def test_an_unknown_tool_is_an_error() -> None:
    report = validate(_workflow("shell.exec", {"command": "ls"}), _context())

    assert _codes(report) == [("UNKNOWN_TOOL", "call")]


def test_a_tool_the_organization_has_not_been_granted_is_a_missing_permission() -> None:
    report = validate(_workflow("email.search", {}, "mail-1"), _context(granted=False))

    assert _codes(report) == [("MISSING_PERMISSION", "call")]
    assert "email.search" in report.issues[0].message


def test_argument_schema_errors_are_reported_without_echoing_values() -> None:
    report = validate(
        _workflow("email.search", {"limit": 500, "bogus": "secret-value-123"}, "mail-1"),
        _context(),
    )

    assert {code for code, _ in _codes(report)} == {"INVALID_TOOL_ARGUMENTS"}
    assert "secret-value-123" not in " ".join(i.message for i in report.issues)
    assert any("limit" in i.message for i in report.issues)


def test_missing_required_arguments_are_reported() -> None:
    report = validate(_workflow("email.summarize", {}), _context())

    assert _codes(report) == [("INVALID_TOOL_ARGUMENTS", "call")]


def test_expression_arguments_are_resolved_at_run_time_so_they_satisfy_the_schema() -> None:
    report = validate(_workflow("email.summarize", {"messages": {"expr": "messages"}}), _context())

    assert report.valid, report.issues


def test_a_tool_that_needs_a_connection_without_one_reports_missing_credentials() -> None:
    report = validate(_workflow("email.search", {"limit": 3}), _context())

    assert _codes(report) == [("MISSING_CREDENTIALS", "call")]


def test_an_unavailable_or_wrong_kind_of_connection_reports_missing_credentials() -> None:
    unknown = validate(_workflow("email.search", {}, "nope"), _context())
    wrong_kind = validate(_workflow("email.search", {}, "crm-1"), _context())

    assert _codes(unknown) == [("MISSING_CREDENTIALS", "call")]
    assert _codes(wrong_kind) == [("MISSING_CREDENTIALS", "call")]


def test_a_workflow_with_a_tool_node_and_no_tool_catalogue_cannot_be_valid() -> None:
    report = validate(_workflow("email.search", {}, "mail-1"), ValidationContext())

    assert ("UNKNOWN_TOOL", "call") in _codes(report)
