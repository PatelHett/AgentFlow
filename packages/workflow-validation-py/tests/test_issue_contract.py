"""Seam 2: the issue format is a contract with the frontend; codes are stable constants."""

import json
from typing import Any

from workflow_schema.validation_report import IssueCode, Severity
from workflow_validation import ValidationContext, validate

ISSUE_FIELDS = {"code", "severity", "message", "node_id", "edge_id", "suggested_resolution"}

# Published API values. Adding a code is fine; renaming or removing one breaks clients, so
# this literal list must only ever grow.
PUBLISHED_CODES = {
    "BRANCH_MISSING_ELSE",
    "BRANCH_DUPLICATE_CASE",
    "BRANCH_HANDLE_UNKNOWN",
    "JOIN_WITHOUT_FANOUT",
    "JOIN_TOO_FEW_INPUTS",
    "JOIN_TOO_MANY_INPUTS",
    "JOIN_INVALID_POLICY",
    "JOIN_REQUIRED",
    "FANOUT_TOO_WIDE",
    "FOR_EACH_UNBOUNDED",
    "FOR_EACH_CONCURRENCY_TOO_HIGH",
    "FOR_EACH_BODY_INVALID",
    "NESTING_TOO_DEEP",
    "IMPLICIT_JOIN",
    "BROKEN_CONNECTION",
    "DUPLICATE_ID",
    "INCOMPATIBLE_EDGE_TYPES",
    "INVALID_EDGE",
    "INVALID_NODE_CONFIG",
    "INVALID_TRIGGER_CONFIG",
    "MISSING_CREDENTIALS",
    "MISSING_PERMISSION",
    "UNKNOWN_TOOL",
    "INVALID_TOOL_ARGUMENTS",
    "MALFORMED_ENTRY",
    "INVALID_TOOL_SCHEMA",
    "PRIVATE_DATA_REACHES_EGRESS",
    "AGENT_PRIVATE_AND_EGRESS_TOOLS",
    "UNKNOWN_REFERENCE_ROOT",
    "REFERENCE_UNKNOWN_NODE",
    "REFERENCE_UNKNOWN_PORT",
    "REFERENCE_FORWARD",
    "REFERENCE_NOT_PURE",
    "REFERENCE_TOO_DEEP",
    "REFERENCE_TYPE_MISMATCH",
    "REFERENCE_LIMIT_EXCEEDED",
    "ITEM_OUTSIDE_FOR_EACH",
    "MULTIPLE_OUTPUT_NODES",
    "OUTPUT_NODE_HAS_SUCCESSOR",
    "OUTPUT_UNFED",
    "UNKNOWN_AGENT_VERSION",
    "AGENT_VERSION_NOT_VISIBLE",
    "DEPRECATED_NODE",
    "EVALUATOR_NOT_FOUND",
    "EVALUATOR_NESTED",
    "EVALUATOR_SENSITIVE_TOOL",
    "EVALUATOR_SAME_AGENT",
    "EVALUATOR_NO_STRUCTURED_OUTPUT",
    "EVALUATOR_BUDGET_TIGHT",
    "RUBRIC_INVALID",
    "MISSING_REQUIRED_FIELD",
    "MISSING_TRIGGER",
    "UNFED_INPUT",
    "UNKNOWN_NODE_TYPE",
    "UNREACHABLE_NODE",
    "UNSUPPORTED_CYCLE",
}


def _problem_workflow() -> dict[str, Any]:
    def node(node_id: str, type_: str, category: str, config: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": node_id,
            "type": type_,
            "category": category,
            "config": config,
            "metadata": {"label": node_id, "position": {"x": 0, "y": 0}},
        }

    return {
        "nodes": [
            node("a", "action.http", "action", {"method": "GET"}),
            node("b", "action.transform", "action", {"expression": "1"}),
        ],
        "edges": [{"id": "e1", "source": "a", "target": "zzz"}],
    }


def test_every_issue_serializes_with_exactly_the_published_fields() -> None:
    report = json.loads(validate(_problem_workflow(), ValidationContext()).model_dump_json())

    assert set(report) == {"valid", "error_count", "warning_count", "issues"}
    assert report["valid"] is False
    assert len(report["issues"]) >= 3
    for issue in report["issues"]:
        assert set(issue) == ISSUE_FIELDS
        assert issue["severity"] in {"error", "warning"}
        assert issue["message"] and issue["suggested_resolution"]


def test_counts_match_the_issues() -> None:
    report = validate(_problem_workflow(), ValidationContext())

    errors = [i for i in report.issues if i.severity is Severity.ERROR]
    assert report.error_count == len(errors)
    assert report.warning_count == len(report.issues) - len(errors)


def test_issue_codes_are_stable_constants() -> None:
    assert {code.value for code in IssueCode} == PUBLISHED_CODES
    assert all(code.value == code.name for code in IssueCode)
