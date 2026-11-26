"""ADR-031 labels on the built-in Tools (integration of ADR-019, 021, 022 with 031): a Tool that
sends data out declares ``egress``, a Tool that returns mailbox or calendar content declares
``private_data``. The separation rule is only as good as these labels."""

from agentflow_tools import default_tool_registry

EGRESS = {"http.request", "web.fetch", "web.search"}
PRIVATE = {"mailbox.read", "email.search", "email.summarize", "calendar.lookup"}


def test_every_builtin_tool_that_sends_data_out_is_egress_and_every_mailbox_tool_is_private() -> (
    None
):
    registry = default_tool_registry()
    descriptors = {d.name: d for d in registry.describe_all()}

    assert {n for n, d in descriptors.items() if d.egress} == EGRESS
    assert {n for n, d in descriptors.items() if d.private_data} == PRIVATE
    assert all(d.content_trust == "untrusted" for d in descriptors.values())
