import { describe, expect, it } from "vitest";

import {
  addNode,
  createEditorState,
  renameNode,
  updateNodeConfig,
  type EditorState,
} from "./editorState";

function withOne(type: Parameters<typeof addNode>[1]): [EditorState, string] {
  const state = addNode(createEditorState({ schema_version: "1.0", nodes: [], edges: [] }), type, {
    x: 0,
    y: 0,
  });
  return [state, state.document.graph.nodes[0]?.id ?? ""];
}

describe("node configuration", () => {
  it("updates a config field of the node and leaves the others alone", () => {
    const [state, id] = withOne("action.http");

    const next = updateNodeConfig(state, id, { url: "https://example.com/api", method: "POST" });

    expect(next.document.graph.nodes[0]?.config).toEqual({
      method: "POST",
      url: "https://example.com/api",
    });
    expect(next.document.graph.nodes[0]?.metadata.label).toBe("HTTP request");
  });

  it("does not mutate the previous state", () => {
    const [state, id] = withOne("action.http");

    updateNodeConfig(state, id, { url: "https://example.com" });

    expect(state.document.graph.nodes[0]?.config).toMatchObject({ url: "" });
  });

  it("drops an optional field that is cleared instead of saving an empty string", () => {
    const [state, id] = withOne("agent.llm");
    const withModel = updateNodeConfig(state, id, { prompt: "Summarize", model: "gpt-4.1-mini" });

    const cleared = updateNodeConfig(withModel, id, { model: "" });

    expect(cleared.document.graph.nodes[0]?.config).toEqual({ prompt: "Summarize" });
  });

  it("renames a node through its label", () => {
    const [state, id] = withOne("trigger.manual");

    const next = renameNode(state, id, "Start here");

    expect(next.document.graph.nodes[0]?.metadata.label).toBe("Start here");
  });

  it("ignores updates for nodes that do not exist", () => {
    const [state] = withOne("trigger.manual");

    expect(updateNodeConfig(state, "ghost", { url: "x" })).toBe(state);
  });
});
