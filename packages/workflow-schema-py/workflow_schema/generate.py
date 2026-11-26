"""Generate the canonical JSON Schema from the Pydantic models.

Usage: ``python -m workflow_schema.generate`` writes the schema, ``--check`` fails if the
committed file is stale. The schema root is ``WorkflowGraph``; ``WorkflowVersion`` and the ADR-007
``ValidationReport`` / ``ValidationIssue`` are in ``$defs``.
"""

import json
import sys
from pathlib import Path
from typing import Any

from pydantic.json_schema import models_json_schema

from workflow_schema.models import WorkflowGraph, WorkflowVersion
from workflow_schema.ports import PORT_CONTRACTS, PortContract
from workflow_schema.validation_report import ValidationReport

SCHEMA_PATH = (
    Path(__file__).resolve().parents[2] / "workflow-schema" / "schema" / "workflow.schema.json"
)
PORT_CONTRACTS_TS_PATH = (
    Path(__file__).resolve().parents[2]
    / "workflow-schema"
    / "src"
    / "generated"
    / "port-contracts.ts"
)
SCHEMA_ID = "urn:agentflow:schema:workflow:1.0"


def _strip_property_titles(node: object) -> None:
    """Drop Pydantic's auto-generated per-field titles; they only bloat generated TS type names."""
    if isinstance(node, dict):
        properties = node.get("properties")
        if isinstance(properties, dict):
            for prop in properties.values():
                if isinstance(prop, dict):
                    prop.pop("title", None)
        for value in node.values():
            _strip_property_titles(value)
    elif isinstance(node, list):
        for item in node:
            _strip_property_titles(item)


def build_schema() -> dict[str, Any]:
    _, definitions = models_json_schema(
        [
            (WorkflowGraph, "validation"),
            (WorkflowVersion, "validation"),
            (ValidationReport, "validation"),
        ],
        ref_template="#/$defs/{model}",
    )
    defs = definitions["$defs"]
    _strip_property_titles(defs)
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": SCHEMA_ID,
        "title": "WorkflowGraph",
        "$ref": "#/$defs/WorkflowGraph",
        "$defs": defs,
    }


def render() -> str:
    return json.dumps(build_schema(), indent=2, sort_keys=True) + "\n"


def _ts_ports(contract: PortContract, side: str) -> str:
    fields = contract.inputs if side == "inputs" else contract.outputs
    items = ", ".join(
        f'{{ name: "{p.name}", type: "{p.type.value}", required: {str(p.required).lower()} }}'
        for p in fields
    )
    return f"[{items}]"


def render_port_contracts_ts() -> str:
    """The canonical port contracts (``ports.py``) as a typed TypeScript constant for the editor."""
    lines = [
        "/* GENERATED from workflow_schema/ports.py by `python -m workflow_schema.generate`. */",
        "/* Do not edit. */",
        'import type { DataType } from "./workflow";',
        "",
        "export interface PortContractField {",
        "  name: string;",
        "  type: DataType;",
        "  required: boolean;",
        "}",
        "",
        "export interface PortContract {",
        "  inputs: PortContractField[];",
        "  outputs: PortContractField[];",
        "}",
        "",
        "export const PORT_CONTRACTS = {",
    ]
    for node_type, contract in PORT_CONTRACTS.items():
        lines.append(
            f'  "{node_type}": {{ inputs: {_ts_ports(contract, "inputs")}, '
            f'outputs: {_ts_ports(contract, "outputs")} }},'
        )
    lines += ["} as const satisfies Record<string, PortContract>;", ""]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    if "--check" in argv:
        if SCHEMA_PATH.read_text() != render():
            sys.stderr.write("workflow.schema.json is stale: run `make schema`\n")
            return 1
        if PORT_CONTRACTS_TS_PATH.read_text() != render_port_contracts_ts():
            sys.stderr.write("port-contracts.ts is stale: run `make schema`\n")
            return 1
        return 0
    SCHEMA_PATH.write_text(render())
    PORT_CONTRACTS_TS_PATH.write_text(render_port_contracts_ts())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
