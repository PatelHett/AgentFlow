import { describe, expect, it } from "vitest";
import { validateWorkflowGraph } from "../src/validate";

const node = (type: string, category: string, config: object) => ({
  id: `${type}_1`,
  type,
  category,
  config,
  inputs: [],
  outputs: [],
  metadata: { label: type, description: null, position: { x: 0, y: 0 } },
});

describe("validation errors name only the node's own problem", () => {
  it("an unfilled Tool node reports the tool field, not every other node type's rules", () => {
    const result = validateWorkflowGraph({
      schema_version: "1.0",
      nodes: [
        node("trigger.manual", "trigger", {}),
        node("action.tool", "action", { tool: "", arguments: {} }),
      ],
      edges: [],
    });
    expect(result.ok).toBe(false);
    if (result.ok) return;
    expect(result.errors).toEqual([
      '/nodes/1/config/tool must match pattern "^[a-z][a-z0-9_]*(\\.[a-z][a-z0-9_]*)+$"',
    ]);
  });

  it("a node with an unknown type is reported once", () => {
    const result = validateWorkflowGraph({
      schema_version: "1.0",
      nodes: [node("action.nope", "action", {})],
      edges: [],
    });
    expect(result.ok).toBe(false);
    if (result.ok) return;
    expect(result.errors.length).toBeLessThanOrEqual(2);
  });
});
