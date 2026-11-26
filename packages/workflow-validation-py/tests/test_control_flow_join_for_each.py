"""ADR-024 seam: Join and For-Each rules through validate() (helpers from test_control_flow)."""

from typing import Any

from workflow_validation import ToolInfo, ValidationContext, validate

CTX = ValidationContext()


def node(node_id: str, type_: str, config: dict[str, Any] | None = None) -> dict[str, Any]:
    port = {"name": "payload", "type": "any", "required": True}
    return {
        "id": node_id,
        "type": type_,
        "category": type_.split(".")[0],
        "config": config if config is not None else {},
        "inputs": [] if type_.startswith("trigger.") else [port],
        "outputs": [port],
        "metadata": {"label": node_id, "description": None, "position": {"x": 0, "y": 0}},
        "execution": {"timeout_seconds": None, "max_attempts": 1, "retry_backoff_seconds": 0},
    }


def edge(source: str, target: str, handle: str | None = None) -> dict[str, Any]:
    return {"id": f"{source}-{target}", "source": source, "target": target, "source_handle": handle}


def graph(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> dict[str, Any]:
    return {"schema_version": "1.0", "nodes": nodes, "edges": edges}


def trigger() -> dict[str, Any]:
    return node("start", "trigger.manual")


def tf(node_id: str, expression: str = "1") -> dict[str, Any]:
    return node(node_id, "action.transform", {"expression": expression})


def codes(definition: dict[str, Any]) -> set[str]:
    return {i.code.value for i in validate(definition, CTX).issues}


def for_each(
    body_nodes: list[dict[str, Any]],
    body_edges: list[dict[str, Any]],
    node_id: str = "loop",
    **config: Any,  # noqa: ANN401
) -> dict[str, Any]:
    return node(
        node_id,
        "control.for_each",
        {
            "items": "{{ payload.items }}",
            "body": {"nodes": body_nodes, "edges": body_edges},
            **config,
        },
    )


def join(policy: str = "all") -> dict[str, Any]:
    return node("j", "control.join", {"policy": policy})


def fan(*, policy: str = "all") -> dict[str, Any]:
    return graph(
        [trigger(), tf("a"), tf("b"), join(policy)],
        [edge("start", "a"), edge("start", "b"), edge("a", "j"), edge("b", "j")],
    )


def test_a_join_after_a_fan_out_is_valid_for_every_policy() -> None:
    for policy in ("all", "any", "optional"):
        assert codes(fan(policy=policy)) == set()


def test_a_join_with_one_incoming_edge_is_rejected() -> None:
    definition = graph([trigger(), tf("a"), join()], [edge("start", "a"), edge("a", "j")])
    assert "JOIN_TOO_FEW_INPUTS" in codes(definition)


def test_a_join_without_a_common_fan_out_is_rejected() -> None:
    other = node("start2", "trigger.manual")
    definition = graph(
        [trigger(), other, tf("a"), tf("b"), join()],
        [edge("start", "a"), edge("start2", "b"), edge("a", "j"), edge("b", "j")],
    )
    assert "JOIN_WITHOUT_FANOUT" in codes(definition)


def test_an_unknown_join_policy_is_rejected_with_its_own_code() -> None:
    assert "JOIN_INVALID_POLICY" in codes(fan(policy="most"))


def test_converging_a_fan_out_without_a_join_is_rejected_but_an_output_node_only_warns() -> None:
    plain = graph(
        [trigger(), tf("a"), tf("b"), tf("c")],
        [edge("start", "a"), edge("start", "b"), edge("a", "c"), edge("b", "c")],
    )
    assert "JOIN_REQUIRED" in codes(plain)
    out = graph(
        [trigger(), tf("a"), tf("b"), node("out", "output")],
        [edge("start", "a"), edge("start", "b"), edge("a", "out"), edge("b", "out")],
    )
    report = validate(out, CTX)
    assert report.valid
    assert {i.code.value for i in report.issues} == {"IMPLICIT_JOIN"}


def loop_graph(**config: Any) -> dict[str, Any]:  # noqa: ANN401
    return graph([trigger(), for_each([tf("b1", "item.x")], [], **config)], [edge("start", "loop")])


def test_max_items_over_100_and_concurrency_over_5_are_rejected_at_save() -> None:
    assert "FOR_EACH_UNBOUNDED" in codes(loop_graph(max_items=101))
    assert "FOR_EACH_CONCURRENCY_TOO_HIGH" in codes(loop_graph(concurrency=6))
    assert codes(loop_graph(max_items=100, concurrency=5)) == set()


def test_items_must_be_one_list_reference() -> None:
    assert "FOR_EACH_UNBOUNDED" in codes(loop_graph(items="literal"))


def test_nesting_depth_three_is_rejected_and_two_is_allowed() -> None:
    inner = for_each([tf("leaf")], [], node_id="inner", items="{{ item.rows }}")
    ok = graph([trigger(), for_each([inner], [], node_id="outer")], [edge("start", "outer")])
    assert "NESTING_TOO_DEEP" not in codes(ok)
    innermost = for_each([tf("leaf")], [], node_id="innermost", items="{{ item.rows }}")
    middle = for_each([innermost], [], node_id="middle", items="{{ item.rows }}")
    deep = graph([trigger(), for_each([middle], [], node_id="outer")], [edge("start", "outer")])
    assert "NESTING_TOO_DEEP" in codes(deep)


def test_an_invalid_body_is_rejected() -> None:
    two_entries = graph([trigger(), for_each([tf("b1"), tf("b2")], [])], [edge("start", "loop")])
    assert "FOR_EACH_BODY_INVALID" in codes(two_entries)
    trig = graph([trigger(), for_each([node("t2", "trigger.manual")], [])], [edge("start", "loop")])
    assert "FOR_EACH_BODY_INVALID" in codes(trig)
    crossing = graph(
        [trigger(), tf("outside"), for_each([tf("b1")], [])],
        [edge("start", "loop"), edge("start", "outside"), edge("outside", "b1")],
    )
    assert "FOR_EACH_BODY_INVALID" in codes(crossing)
    big = for_each(
        [tf(f"n{i}") for i in range(21)], [edge(f"n{i}", f"n{i + 1}") for i in range(20)]
    )
    assert "FOR_EACH_BODY_INVALID" in codes(graph([trigger(), big], [edge("start", "loop")]))


def test_item_references_work_in_the_body_and_are_rejected_outside() -> None:
    tool_ctx = ValidationContext(
        tools=(
            ToolInfo(
                name="demo.echo",
                input_schema={"type": "object", "properties": {"text": {"type": "string"}}},
            ),
        )
    )

    def echo(node_id: str) -> dict[str, Any]:
        return node(
            node_id, "action.tool", {"tool": "demo.echo", "arguments": {"text": "{{ item.name }}"}}
        )

    inside = graph([trigger(), for_each([echo("b1")], [])], [edge("start", "loop")])
    assert "ITEM_OUTSIDE_FOR_EACH" not in {i.code.value for i in validate(inside, tool_ctx).issues}
    outside = graph([trigger(), echo("e")], [edge("start", "e")])
    assert "ITEM_OUTSIDE_FOR_EACH" in {i.code.value for i in validate(outside, tool_ctx).issues}


def test_a_branch_with_more_than_ten_cases_is_rejected() -> None:
    many = node(
        "br",
        "condition.branch",
        {"cases": [{"name": f"c{i}", "expression": "true"} for i in range(11)]},
    )
    assert "INVALID_NODE_CONFIG" in codes(graph([trigger(), many], [edge("start", "br")]))


def test_body_nodes_are_validated_like_top_level_nodes() -> None:
    bad = for_each([node("b1", "action.transform", {})], [])
    assert "MISSING_REQUIRED_FIELD" in codes(graph([trigger(), bad], [edge("start", "loop")]))
