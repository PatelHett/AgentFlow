"""Seam 1: rule-by-rule behavior through the public validate() interface (ADR-007)."""

from typing import Any

import pytest

from workflow_validation import IntegrationConnection, ValidationContext, validate

CATEGORY = {
    "trigger.manual": "trigger",
    "trigger.schedule": "trigger",
    "action.http": "action",
    "action.transform": "action",
    "approval.human": "action",
    "condition.branch": "condition",
    "agent.llm": "agent",
}
NO_CONTEXT = ValidationContext()


def port(name: str, type_: str = "object", required: bool = True) -> dict[str, Any]:
    return {"name": name, "type": type_, "required": required}


def node(
    node_id: str,
    type_: str,
    config: dict[str, Any] | None = None,
    inputs: list[dict[str, Any]] | None = None,
    outputs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "id": node_id,
        "type": type_,
        "category": CATEGORY[type_],
        "config": config if config is not None else {},
        "inputs": inputs or [],
        "outputs": outputs or [],
        "metadata": {"label": node_id, "description": None, "position": {"x": 0, "y": 0}},
        "execution": {"timeout_seconds": None, "max_attempts": 1, "retry_backoff_seconds": 0},
    }


def edge(edge_id: str, source: str, target: str, handle: str | None = None) -> dict[str, Any]:
    return {"id": edge_id, "source": source, "target": target, "source_handle": handle}


def workflow(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> dict[str, Any]:
    return {"schema_version": "1.0", "nodes": nodes, "edges": edges}


def valid_workflow() -> dict[str, Any]:
    return workflow(
        [
            node("start", "trigger.manual", outputs=[port("payload")]),
            node(
                "shape",
                "action.transform",
                {"expression": "payload.name"},
                inputs=[port("payload")],
                outputs=[port("name", "string")],
            ),
        ],
        [edge("e1", "start", "shape")],
    )


def test_valid_workflow_has_no_issues() -> None:
    report = validate(valid_workflow(), NO_CONTEXT)

    assert report.valid is True
    assert report.issues == ()
    assert (report.error_count, report.warning_count) == (0, 0)


def test_missing_trigger_is_an_error() -> None:
    definition = valid_workflow()
    definition["nodes"] = [definition["nodes"][1]]
    definition["edges"] = []

    report = validate(definition, NO_CONTEXT)

    assert report.valid is False
    codes = [(i.code, i.severity, i.node_id) for i in report.issues]
    assert ("MISSING_TRIGGER", "error", None) in codes


def test_edge_to_unknown_node_is_a_broken_connection() -> None:
    definition = valid_workflow()
    definition["edges"] = [edge("e1", "start", "shape"), edge("e2", "shape", "ghost")]

    report = validate(definition, NO_CONTEXT)

    assert [(i.code, i.severity, i.edge_id, i.node_id) for i in report.issues] == [
        ("BROKEN_CONNECTION", "error", "e2", "ghost")
    ]


def test_node_not_reachable_from_a_trigger_is_an_error() -> None:
    definition = valid_workflow()
    definition["nodes"].append(node("island", "action.transform", {"expression": "1"}))

    report = validate(definition, NO_CONTEXT)

    assert [(i.code, i.severity, i.node_id) for i in report.issues] == [
        ("UNREACHABLE_NODE", "error", "island")
    ]


def test_cycle_is_reported_once_per_loop_and_self_loops_count() -> None:
    nodes = [
        node("start", "trigger.manual"),
        node("a", "action.transform", {"expression": "1"}),
        node("b", "action.transform", {"expression": "1"}),
        node("c", "action.transform", {"expression": "1"}),
    ]
    edges = [
        edge("e1", "start", "a"),
        edge("e2", "a", "b"),
        edge("e3", "b", "a"),
        edge("e4", "b", "c"),
        edge("e5", "c", "c"),
    ]

    report = validate(workflow(nodes, edges), NO_CONTEXT)

    assert [(i.code, i.severity, i.node_id) for i in report.issues] == [
        ("UNSUPPORTED_CYCLE", "error", "a"),
        ("UNSUPPORTED_CYCLE", "error", "c"),
    ]


def _with_http_config(config: dict[str, Any]) -> dict[str, Any]:
    definition = valid_workflow()
    definition["nodes"].append(node("call", "action.http", config))
    definition["edges"].append(edge("e2", "shape", "call"))
    return definition


def test_missing_required_config_field_is_reported_with_its_path() -> None:
    report = validate(_with_http_config({"method": "GET"}), NO_CONTEXT)

    assert [(i.code, i.severity, i.node_id) for i in report.issues] == [
        ("MISSING_REQUIRED_FIELD", "error", "call")
    ]
    assert "config.url" in report.issues[0].message


def test_config_value_violating_the_node_type_schema_is_invalid_configuration() -> None:
    report = validate(_with_http_config({"method": "FETCH", "url": "https://x.test"}), NO_CONTEXT)

    assert [(i.code, i.severity, i.node_id) for i in report.issues] == [
        ("INVALID_NODE_CONFIG", "error", "call")
    ]
    assert "config.method" in report.issues[0].message


def _with_schedule(cron: str, timezone: str = "UTC") -> dict[str, Any]:
    definition = valid_workflow()
    definition["nodes"].append(
        node("cron", "trigger.schedule", {"cron": cron, "timezone": timezone})
    )
    definition["edges"].append(edge("e2", "cron", "shape"))
    return definition


@pytest.mark.parametrize(
    ("cron", "timezone"),
    [
        ("61 * * * *", "UTC"),
        ("* * * *", "UTC"),
        ("every day", "UTC"),
        ("*/0 * * * *", "UTC"),
        ("30-10 * * * *", "UTC"),
        ("0 9 * * 1-5", "Mars/Olympus"),
    ],
)
def test_invalid_schedule_trigger_config_is_reported(cron: str, timezone: str) -> None:
    report = validate(_with_schedule(cron, timezone), NO_CONTEXT)

    assert [(i.code, i.severity, i.node_id) for i in report.issues] == [
        ("INVALID_TRIGGER_CONFIG", "error", "cron")
    ]


@pytest.mark.parametrize(
    "cron", ["0 9 * * 1-5", "*/15 * * * *", "0 0 1 JAN,JUL *", "5-10/2 * * * 0"]
)
def test_valid_schedule_trigger_config_is_accepted(cron: str) -> None:
    assert validate(_with_schedule(cron, "Europe/Berlin"), NO_CONTEXT).issues == ()


def _typed_pair(out_type: str, in_type: str) -> dict[str, Any]:
    return workflow(
        [
            node("start", "trigger.manual", outputs=[port("value", out_type)]),
            node("shape", "action.transform", {"expression": "1"}, inputs=[port("value", in_type)]),
        ],
        [edge("e1", "start", "shape")],
    )


def test_incompatible_port_types_on_an_edge_are_an_error() -> None:
    report = validate(_typed_pair("string", "object"), NO_CONTEXT)

    assert [(i.code, i.severity, i.node_id, i.edge_id) for i in report.issues] == [
        ("INCOMPATIBLE_EDGE_TYPES", "error", "shape", "e1")
    ]
    assert "string" in report.issues[0].message
    assert "object" in report.issues[0].message


@pytest.mark.parametrize(
    ("out_type", "in_type"),
    [("string", "string"), ("integer", "number"), ("object", "any"), ("any", "array")],
)
def test_compatible_port_types_are_accepted(out_type: str, in_type: str) -> None:
    assert validate(_typed_pair(out_type, in_type), NO_CONTEXT).issues == ()


def test_required_input_that_no_incoming_edge_provides_is_a_warning() -> None:
    definition = _typed_pair("string", "string")
    definition["nodes"][1]["inputs"].append(port("other", "string"))

    report = validate(definition, NO_CONTEXT)

    assert report.valid is True
    assert [(i.code, i.severity, i.node_id) for i in report.issues] == [
        ("UNFED_INPUT", "warning", "shape")
    ]


def _with_connection(connection_id: str | None) -> dict[str, Any]:
    return _with_http_config(
        {"method": "GET", "url": "https://api.test", "connection_id": connection_id}
    )


def test_reference_to_unavailable_connection_is_missing_credentials() -> None:
    report = validate(_with_connection("crm-prod"), NO_CONTEXT)

    assert [(i.code, i.severity, i.node_id) for i in report.issues] == [
        ("MISSING_CREDENTIALS", "error", "call")
    ]
    assert "crm-prod" in report.issues[0].message


def test_connection_without_the_required_permission_is_an_error() -> None:
    context = ValidationContext(
        connections=(IntegrationConnection(id="crm-prod", provider="crm", permissions=frozenset()),)
    )

    report = validate(_with_connection("crm-prod"), context)

    assert [(i.code, i.severity, i.node_id) for i in report.issues] == [
        ("MISSING_PERMISSION", "error", "call")
    ]
    assert "http.request" in report.issues[0].message


def test_available_connection_with_permission_is_accepted() -> None:
    context = ValidationContext(
        connections=(
            IntegrationConnection(
                id="crm-prod", provider="crm", permissions=frozenset({"http.request"})
            ),
        )
    )

    assert validate(_with_connection("crm-prod"), context).issues == ()
    assert validate(_with_connection(None), NO_CONTEXT).issues == ()


def test_duplicate_node_and_edge_ids_are_errors() -> None:
    definition = valid_workflow()
    definition["nodes"].append(node("shape", "action.transform", {"expression": "1"}))
    definition["edges"].append(edge("e1", "start", "shape"))

    report = validate(definition, NO_CONTEXT)

    assert [(i.code, i.node_id, i.edge_id) for i in report.issues] == [
        ("DUPLICATE_ID", None, "e1"),
        ("DUPLICATE_ID", "shape", None),
    ]


def test_edge_into_a_trigger_is_an_invalid_edge() -> None:
    definition = valid_workflow()
    definition["edges"].append(edge("e2", "shape", "start"))

    report = validate(definition, NO_CONTEXT)

    assert ("INVALID_EDGE", "error", "start", "e2") in [
        (i.code, i.severity, i.node_id, i.edge_id) for i in report.issues
    ]


def test_source_handle_is_only_valid_on_condition_branches() -> None:
    definition = valid_workflow()
    definition["edges"] = [edge("e1", "start", "shape", "true")]

    report = validate(definition, NO_CONTEXT)

    assert [(i.code, i.severity, i.edge_id) for i in report.issues] == [
        ("INVALID_EDGE", "error", "e1")
    ]


def test_category_not_matching_the_node_type_is_invalid_configuration() -> None:
    definition = valid_workflow()
    definition["nodes"][1]["category"] = "agent"
    definition["nodes"][1]["surprise"] = 1

    report = validate(definition, NO_CONTEXT)

    assert [(i.code, i.node_id) for i in report.issues] == [
        ("INVALID_NODE_CONFIG", "shape"),
        ("INVALID_NODE_CONFIG", "shape"),
    ]


def test_unknown_node_type_is_reported() -> None:
    definition = valid_workflow()
    definition["nodes"].append({**node("odd", "action.transform"), "type": "action.teleport"})
    definition["edges"].append(edge("e2", "shape", "odd"))

    report = validate(definition, NO_CONTEXT)

    assert [(i.code, i.node_id) for i in report.issues] == [("UNKNOWN_NODE_TYPE", "odd")]
