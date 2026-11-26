"""The canonical typed port contract of every node type (ADR-005, ADR-019).

One source of truth for the editor catalog, the generator and the validator: every node takes a
single ``payload`` input (triggers take none) and produces a single ``payload`` output. Uniform
names mean the by-name matching of the validator (ADR-007) and the by-declared-port check of the
editor always agree. The types say what flows: a trigger produces the run input object, an LLM
produces text, an approval its decision, and everything else passes ``any`` data through.

``python -m workflow_schema.generate`` renders this table into
``packages/workflow-schema/src/generated/port-contracts.ts`` for the editor.
"""

from dataclasses import dataclass

from workflow_schema.models import DataType, PortField


@dataclass(frozen=True)
class PortContract:
    inputs: tuple[PortField, ...]
    outputs: tuple[PortField, ...]


def _payload(type_: DataType) -> PortField:
    return PortField(name="payload", type=type_, required=True)


def _node(output: DataType, *, takes_input: bool = True) -> PortContract:
    inputs = (_payload(DataType.ANY),) if takes_input else ()
    return PortContract(inputs=inputs, outputs=(_payload(output),))


PORT_CONTRACTS: dict[str, PortContract] = {
    "trigger.manual": _node(DataType.OBJECT, takes_input=False),
    "trigger.schedule": _node(DataType.OBJECT, takes_input=False),
    "trigger.webhook": _node(DataType.OBJECT, takes_input=False),
    "action.http": _node(DataType.ANY),
    "action.tool": _node(DataType.ANY),
    "action.transform": _node(DataType.ANY),
    "approval.human": _node(DataType.BOOLEAN),
    "condition.branch": _node(DataType.ANY),
    "agent.llm": _node(DataType.STRING),
    "agent.run": _node(DataType.ANY),
    "control.join": _node(DataType.OBJECT),
    "control.for_each": _node(DataType.OBJECT),
    # The result-naming node: it consumes data and produces nothing (ADR-019).
    "output": PortContract(inputs=(_payload(DataType.ANY),), outputs=()),
}


def port_contract(node_type: str) -> PortContract:
    return PORT_CONTRACTS[node_type]
