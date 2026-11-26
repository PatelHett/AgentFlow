"""ADR-030 x ADR-024 / ADR-027: Agent Versions named inside a For-Each body or by an Evaluator are
exported as bundle-local keys (never as an organization id) and rewritten again on import."""

import json
import uuid
from typing import Any

from bundle_helpers import edge, node

from app.services.bundle_check import rewrite_agent_keys
from app.services.bundles import build_bundle

WRITER, JUDGE = str(uuid.uuid4()), str(uuid.uuid4())


class _Row:
    def __init__(self, name: str) -> None:
        self.config: dict[str, Any] = {
            "name": name,
            "description": "",
            "system_prompt": "You help.",
            "provider": "openai",
            "model": "gpt-4o-mini",
            "temperature": 0.0,
            "allowed_tools": [],
            "limits": {"max_tokens": 9000, "token_budget": 20000},
            "execution_mode": "approval",
        }


def _definition() -> dict[str, Any]:
    body_agent = node(
        "inner",
        "agent.run",
        "agent",
        {
            "agent_version_id": WRITER,
            "evaluator": {"agent_version_id": JUDGE, "rubric": "Be polite."},
        },
    )
    loop = node(
        "loop",
        "control.for_each",
        "control",
        {"items": "{{ payload.items }}", "body": {"nodes": [body_agent], "edges": []}},
    )
    return {
        "schema_version": "1.0",
        "nodes": [node("start", "trigger.manual", "trigger", {}), loop],
        "edges": [edge("e1", "start", "loop")],
    }


def test_agents_of_a_for_each_body_and_an_evaluator_are_exported_as_keys_and_come_back() -> None:
    bundle = build_bundle(
        name="n",
        description="d",
        definition=_definition(),
        agent_versions={WRITER: _Row("Writer"), JUDGE: _Row("Judge")},  # type: ignore[dict-item]
        refusal_code="bundle_secret_detected",
    )

    text = json.dumps(bundle)
    assert WRITER not in text and JUDGE not in text  # no organization-scoped id leaves
    assert {a["key"] for a in bundle["agents"]} == {"writer", "judge"}
    assert all(a["config"]["limits"]["max_tokens"] == 9000 for a in bundle["agents"])
    inner = bundle["workflow"]["definition"]["nodes"][1]["config"]["body"]["nodes"][0]["config"]
    assert inner["agent_key"] == "writer" and inner["evaluator"]["agent_key"] == "judge"

    back = rewrite_agent_keys(bundle["workflow"]["definition"], {"writer": "w-id", "judge": "j-id"})
    again = back["nodes"][1]["config"]["body"]["nodes"][0]["config"]
    assert again["agent_version_id"] == "w-id" and again["evaluator"]["agent_version_id"] == "j-id"
