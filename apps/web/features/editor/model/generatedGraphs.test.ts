/** Graphs produced by the workflow generator open in the editor with no connection errors. */
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

import { PORT_CONTRACTS } from "@agentflow/workflow-schema";

import { contractFor, type NodeType } from "./catalog";
import { checkConnection } from "./connections";
import { loadWorkflowGraph } from "./serialization";

const dir = join(import.meta.dirname, "../../../../../packages/workflow-schema/fixtures/generated");
const files = readdirSync(dir).filter((name) => name.endsWith(".json"));

describe("generator output in the editor", () => {
  it("has fixtures to check", () => {
    expect(files.length).toBeGreaterThan(5);
  });

  it.each(files)("%s loads and every edge passes the editor's connection check", (name) => {
    const parsed = loadWorkflowGraph(JSON.parse(readFileSync(join(dir, name), "utf8")));
    if (!parsed.ok) throw new Error(parsed.errors.join("; "));
    const graph = parsed.graph;

    for (const edge of graph.edges ?? []) {
      const others = { ...graph, edges: (graph.edges ?? []).filter((e) => e.id !== edge.id) };
      expect(
        checkConnection(others, {
          source: edge.source,
          target: edge.target,
          sourceHandle: edge.source_handle ?? null,
        }),
        `edge ${edge.id}`,
      ).toBeNull();
    }
  });
});

describe("the editor catalog", () => {
  it.each(Object.keys(PORT_CONTRACTS) as NodeType[])(
    "uses the canonical port contract for %s",
    (type) => {
      expect(contractFor(type)).toEqual(PORT_CONTRACTS[type]);
    },
  );
});
