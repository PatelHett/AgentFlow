import { describe, expect, it } from "vitest";

import { buildNode, NODE_SPECS, type WorkflowNode } from "../model/catalog";
import { configSummary, PALETTE_SECTIONS, sectionFor } from "./nodeVisuals";

const at = { x: 0, y: 0 };

describe("palette sections", () => {
  it("places every node type in exactly one section", () => {
    for (const spec of NODE_SPECS) {
      const sections = PALETTE_SECTIONS.filter((s) => s.groups.includes(spec.group));
      expect(sections, spec.type).toHaveLength(1);
    }
  });

  it("groups node types the way people look for them", () => {
    expect(PALETTE_SECTIONS.map((s) => s.label)).toEqual([
      "Triggers",
      "AI",
      "Tools",
      "Logic",
      "Output",
    ]);
    expect(sectionFor("approval.human").label).toBe("Logic");
    expect(sectionFor("action.http").label).toBe("Tools");
  });
});

describe("configSummary", () => {
  it("describes a configured HTTP request by method and URL", () => {
    const node = buildNode("action.http", "h", at);
    if (node.type === "action.http") node.config.url = "https://example.com";

    expect(configSummary(node)).toEqual({ text: "GET https://example.com", missing: false });
  });

  it("flags a node that still needs setup", () => {
    expect(configSummary(buildNode("action.tool", "t", at))).toEqual({
      text: "No tool chosen yet",
      missing: true,
    });
  });

  it("describes the schedule of a schedule trigger", () => {
    expect(configSummary(buildNode("trigger.schedule", "s", at)).text).toBe("0 9 * * * (UTC)");
  });

  it("counts For-Each body nodes and names the Join policy", () => {
    expect(configSummary(buildNode("control.for_each", "f", at)).text).toMatch(/0 body nodes/);
    expect(configSummary(buildNode("control.join", "j", at)).text).toMatch(/all/);
  });

  it("has a summary for every node type", () => {
    for (const spec of NODE_SPECS) {
      const node: WorkflowNode = buildNode(spec.type, "n", at);
      expect(configSummary(node).text.length, spec.type).toBeGreaterThan(0);
    }
  });
});
