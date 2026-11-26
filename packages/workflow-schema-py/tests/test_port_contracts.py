"""The one canonical port contract per node type (ADR-005), and its committed TypeScript copy."""

from workflow_schema.generate import PORT_CONTRACTS_TS_PATH, render_port_contracts_ts
from workflow_schema.ports import PORT_CONTRACTS, port_contract

NODE_TYPES = {
    "control.join",
    "control.for_each",
    "trigger.manual",
    "trigger.schedule",
    "trigger.webhook",
    "action.http",
    "action.tool",
    "action.transform",
    "approval.human",
    "condition.branch",
    "agent.llm",
    "agent.run",
    "output",
}


def test_every_node_type_has_exactly_one_contract() -> None:
    assert set(PORT_CONTRACTS) == NODE_TYPES


def test_triggers_take_no_input_and_every_other_node_takes_one_payload() -> None:
    for node_type, contract in PORT_CONTRACTS.items():
        if node_type.startswith("trigger."):
            assert contract.inputs == ()
        else:
            assert [p.name for p in contract.inputs] == ["payload"]
        # the `output` node (ADR-019) names the result and produces nothing
        expected_outputs = [] if node_type == "output" else ["payload"]
        assert [p.name for p in contract.outputs] == expected_outputs


def test_a_trigger_produces_an_object_and_an_llm_produces_text() -> None:
    assert port_contract("trigger.manual").outputs[0].type == "object"
    assert port_contract("agent.llm").outputs[0].type == "string"


def test_committed_typescript_contracts_match_python() -> None:
    assert PORT_CONTRACTS_TS_PATH.read_text() == render_port_contracts_ts(), (
        "port-contracts.ts is stale: run `make schema`"
    )


def test_the_webhook_trigger_outputs_its_payload_object_and_takes_no_input() -> None:
    contract = port_contract("trigger.webhook")

    assert contract.inputs == ()
    assert [(p.name, p.type) for p in contract.outputs] == [("payload", "object")]
