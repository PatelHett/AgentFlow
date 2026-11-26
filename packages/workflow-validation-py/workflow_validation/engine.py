"""Validation entry point: runs every rule over the raw workflow definition.

The definition is a plain mapping (parsed JSON), not a ``WorkflowGraph``: invalid workflows
(cycles, dangling edges, bad config) cannot be constructed as models, but they are exactly what
this engine must diagnose.
"""

from collections.abc import Mapping
from typing import Any

from workflow_schema.validation_report import Severity, ValidationIssue, ValidationReport
from workflow_validation.catalog_rules import (
    check_agent_run_nodes,
    check_deprecated_nodes,
    check_output_nodes,
)
from workflow_validation.context import ValidationContext
from workflow_validation.control_flow import check_control_flow, flatten
from workflow_validation.evaluator_rules import check_evaluators
from workflow_validation.references import check_references
from workflow_validation.rules import (
    check_connections,
    check_cycles,
    check_duplicate_ids,
    check_edge_semantics,
    check_edge_types,
    check_integrations,
    check_node_configs,
    check_reachability,
    check_structure,
    check_tool_nodes,
    check_trigger_configs,
    check_trigger_present,
)
from workflow_validation.separation import check_private_data_separation


def _build_report(unordered: list[ValidationIssue]) -> ValidationReport:
    """Total order (errors first, then code, node, edge, message) so output never depends on
    input ordering."""
    issues = sorted(
        unordered,
        key=lambda i: (
            i.severity is not Severity.ERROR,
            i.code.value,
            i.node_id or "",
            i.edge_id or "",
            i.message,
        ),
    )
    errors = sum(1 for issue in issues if issue.severity is Severity.ERROR)
    return ValidationReport(
        valid=errors == 0,
        error_count=errors,
        warning_count=len(issues) - errors,
        issues=tuple(issues),
    )


def validate(
    workflow_definition: Mapping[str, Any], context: ValidationContext
) -> ValidationReport:
    issues: list[ValidationIssue] = []
    # ADR-024: For-Each body nodes are validated through a flat view of the definition so every
    # node, tool, separation and Reference rule also covers them.
    flat, body_ids = flatten(workflow_definition)
    issues.extend(check_structure(workflow_definition))
    issues.extend(check_trigger_present(workflow_definition))
    issues.extend(check_connections(flat))
    issues.extend(check_reachability(flat))
    issues.extend(check_cycles(workflow_definition))
    issues.extend(check_node_configs(flat))
    issues.extend(check_trigger_configs(flat))
    issues.extend(check_edge_types(flat))
    issues.extend(check_integrations(flat, context))
    issues.extend(check_tool_nodes(flat, context))
    issues.extend(check_duplicate_ids(flat))
    issues.extend(check_edge_semantics(flat))
    issues.extend(check_private_data_separation(flat, context))
    issues.extend(check_output_nodes(workflow_definition))
    issues.extend(check_deprecated_nodes(flat))
    issues.extend(check_agent_run_nodes(flat, context))
    issues.extend(check_references(flat, context, for_each_body=body_ids))
    issues.extend(check_evaluators(flat, context))
    issues.extend(check_control_flow(workflow_definition))
    return _build_report(issues)
