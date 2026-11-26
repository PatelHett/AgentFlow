"""ADR-031 separation rule in the validator: Private Data must not reach an Egress Tool or an Agent
that holds one, unless an Approval node is on the path; one Agent cannot hold both kinds."""

from typing import Any

from workflow_validation import ToolInfo, ValidationContext, validate

OPEN: dict[str, Any] = {"type": "object", "additionalProperties": True}

TOOLS = (
    ToolInfo(name="email.search", input_schema=OPEN, private_data=True),
    ToolInfo(name="email.summarize", input_schema=OPEN, private_data=True),
    ToolInfo(name="web.search", input_schema=OPEN, egress=True),
    ToolInfo(name="text.transform", input_schema=OPEN),
)
CONTEXT = ValidationContext(tools=TOOLS)


def _node(node_id: str, type_: str, config: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "id": node_id,
        "type": type_,
        "category": type_.split(".")[0],
        "config": config or {},
        "inputs": [],
        "outputs": [],
        "metadata": {"label": node_id, "description": None, "position": {"x": 0, "y": 0}},
        "execution": {"timeout_seconds": None, "max_attempts": 1, "retry_backoff_seconds": 0},
    }


def _tool(node_id: str, tool: str) -> dict[str, Any]:
    return _node(node_id, "action.tool", {"tool": tool, "arguments": {}})


def _flow(nodes: list[dict[str, Any]], edges: list[tuple[str, str]]) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "nodes": [_node("start", "trigger.manual"), *nodes],
        "edges": [
            {"id": f"e{i}", "source": s, "target": t, "source_handle": None}
            for i, (s, t) in enumerate([("start", nodes[0]["id"]), *edges])
        ],
    }


def _codes(definition: dict[str, Any]) -> list[tuple[str, str | None, str | None]]:
    return [
        (i.code.value, i.node_id, i.edge_id)
        for i in validate(definition, CONTEXT).issues
        if i.code.value in {"PRIVATE_DATA_REACHES_EGRESS", "AGENT_PRIVATE_AND_EGRESS_TOOLS"}
    ]


def test_private_data_reaching_an_egress_tool_is_an_error_on_the_node_and_the_edge() -> None:
    flow = _flow([_tool("mail", "email.search"), _tool("web", "web.search")], [("mail", "web")])
    assert _codes(flow) == [("PRIVATE_DATA_REACHES_EGRESS", "web", "e1")]
    assert validate(flow, CONTEXT).valid is False


def test_the_taint_follows_the_path_through_other_nodes() -> None:
    flow = _flow(
        [
            _tool("mail", "email.search"),
            _tool("sum", "email.summarize"),
            _tool("web", "web.search"),
        ],
        [("mail", "sum"), ("sum", "web")],
    )
    assert _codes(flow) == [("PRIVATE_DATA_REACHES_EGRESS", "web", "e2")]


def test_an_http_action_is_an_egress_sink_too() -> None:
    flow = _flow(
        [
            _tool("mail", "email.search"),
            _node("post", "action.http", {"method": "POST", "url": "x"}),
        ],
        [("mail", "post")],
    )
    assert [c[:2] for c in _codes(flow)] == [("PRIVATE_DATA_REACHES_EGRESS", "post")]


def test_an_approval_node_on_the_path_clears_it() -> None:
    flow = _flow(
        [
            _tool("mail", "email.search"),
            _node("ok", "approval.human", {"prompt": "send?"}),
            _tool("web", "web.search"),
        ],
        [("mail", "ok"), ("ok", "web")],
    )
    assert _codes(flow) == []


def test_an_approval_on_one_path_does_not_clear_a_path_that_bypasses_it() -> None:
    flow = _flow(
        [
            _tool("mail", "email.search"),
            _node("ok", "approval.human", {"prompt": "send?"}),
            _tool("web", "web.search"),
        ],
        [("mail", "ok"), ("ok", "web"), ("mail", "web")],
    )
    assert [c[:2] for c in _codes(flow)] == [("PRIVATE_DATA_REACHES_EGRESS", "web")]


def test_egress_before_private_data_or_without_it_is_fine() -> None:
    assert _codes(_flow([_tool("web", "web.search")], [])) == []
    flow = _flow([_tool("web", "web.search"), _tool("mail", "email.search")], [("web", "mail")])
    assert _codes(flow) == []
    flow = _flow([_tool("t", "text.transform"), _tool("web", "web.search")], [("t", "web")])
    assert _codes(flow) == []


def test_private_data_into_an_agent_that_holds_an_egress_tool_is_an_error() -> None:
    agent = _node("agent", "agent.llm", {"prompt": "p", "allowed_tools": ["web.search"]})
    flow = _flow([_tool("mail", "email.search"), agent], [("mail", "agent")])
    assert [c[:2] for c in _codes(flow)] == [("PRIVATE_DATA_REACHES_EGRESS", "agent")]


def test_an_agent_that_holds_a_private_tool_taints_everything_after_it() -> None:
    reader = _node("reader", "agent.llm", {"prompt": "p", "allowed_tools": ["email.search"]})
    flow = _flow([reader, _tool("web", "web.search")], [("reader", "web")])
    assert [c[:2] for c in _codes(flow)] == [("PRIVATE_DATA_REACHES_EGRESS", "web")]


def test_one_agent_cannot_hold_a_private_tool_and_an_egress_tool_without_the_override() -> None:
    both = _node(
        "agent", "agent.llm", {"prompt": "p", "allowed_tools": ["email.search", "web.search"]}
    )
    assert [c[:2] for c in _codes(_flow([both], []))] == [
        ("AGENT_PRIVATE_AND_EGRESS_TOOLS", "agent")
    ]
    overridden = _node(
        "agent",
        "agent.llm",
        {
            "prompt": "p",
            "allowed_tools": ["email.search", "web.search"],
            "private_egress_override": True,
        },
    )
    assert _codes(_flow([overridden], [])) == []


def test_unknown_tools_are_ignored_by_these_rules() -> None:
    flow = _flow([_tool("mail", "nope.tool"), _tool("web", "web.search")], [("mail", "web")])
    assert _codes(flow) == []
