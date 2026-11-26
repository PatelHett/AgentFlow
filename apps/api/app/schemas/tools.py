from pydantic import BaseModel


class ToolResponse(BaseModel):
    name: str
    description: str
    enabled: bool  # the organization-level grant
    requires_approval: bool
    sensitive: bool  # sends, writes or deletes: always needs an approved Approval (ADR-020)
    idempotent: bool
    side_effects: str
    connection_kind: str | None
    input_schema: dict[str, object]
    output_schema: dict[str, object]  # ADR-019: the editor derives a Preset's ports from it
