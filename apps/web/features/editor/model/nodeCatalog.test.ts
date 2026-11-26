import { validateWorkflowGraph } from "@agentflow/workflow-schema";
import { describe, expect, it } from "vitest";

import { acceptsInput, contractFor, sourceHandles } from "./catalog";
import { checkConnection } from "./connections";
import { addNode, connect, createEditorState, upgradeLlmNode } from "./editorState";

const empty = () => createEditorState({ schema_version: "1.0", nodes: [], edges: [] });

describe("the output and agent.run node types (ADR-019)", () => {
  it("adds an output node that takes input and produces nothing", () => {
    const state = addNode(empty(), "output", { x: 0, y: 0 });

    const [node] = state.document.graph.nodes;
    expect(node).toMatchObject({ type: "output", category: "output", config: {} });
    expect(contractFor("output").outputs).toEqual([]);
    expect(acceptsInput("output")).toBe(true);
    expect(sourceHandles("output")).toEqual([]);
    expect(validateWorkflowGraph(state.document.graph).ok).toBe(true);
  });

  it("refuses a connection that leaves an output node", () => {
    let state = addNode(empty(), "output", { x: 0, y: 0 });
    state = addNode(state, "action.http", { x: 200, y: 0 });
    const [out, http] = state.document.graph.nodes.map((n) => n.id) as [string, string];

    expect(checkConnection(state.document.graph, { source: out, target: http })).toMatch(
      /output node ends the workflow/i,
    );
  });

  it("adds an agent.run node that names an Agent Version", () => {
    const state = addNode(empty(), "agent.run", { x: 0, y: 0 });

    expect(state.document.graph.nodes[0]).toMatchObject({
      type: "agent.run",
      category: "agent",
      config: { agent_version_id: "", inputs: {} },
    });
  });
});

describe("one-click upgrade of the deprecated agent.llm node", () => {
  const build = () => {
    let state = addNode(empty(), "trigger.manual", { x: 0, y: 0 });
    state = addNode(state, "agent.llm", { x: 200, y: 40 });
    const [trigger, llm] = state.document.graph.nodes.map((n) => n.id) as [string, string];
    const connected = connect(state, { source: trigger, target: llm });
    if (!connected.ok) throw new Error(connected.reason);
    return { state: connected.state, trigger, llm };
  };

  it("replaces the node by an agent.run that keeps its id, place and connections", () => {
    const { state, trigger, llm } = build();

    const upgraded = upgradeLlmNode(state, llm, "av-9");

    const node = upgraded.document.graph.nodes.find((n) => n.id === llm);
    expect(node).toMatchObject({
      type: "agent.run",
      category: "agent",
      config: { agent_version_id: "av-9", inputs: { input: "{{ payload }}" } },
      metadata: { position: { x: 200, y: 40 } },
    });
    expect(upgraded.document.graph.edges).toEqual(state.document.graph.edges);
    expect(upgraded.document.graph.edges?.[0]).toMatchObject({ source: trigger, target: llm });
  });

  it("produces a graph the schema accepts, as a change that can be undone", () => {
    const { state, llm } = build();

    const upgraded = upgradeLlmNode(state, llm, "av-9");

    expect(validateWorkflowGraph(upgraded.document.graph).ok).toBe(true);
    expect(upgraded.document.past).toHaveLength(state.document.past.length + 1);
    // the saved (old) version is untouched: the upgrade is only a pending change
    expect(upgraded.document.savedGraph).toBe(state.document.savedGraph);
  });

  it("leaves any other node alone", () => {
    const { state, trigger } = build();

    expect(upgradeLlmNode(state, trigger, "av-9")).toBe(state);
  });
});
