import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { buildNode } from "../model/catalog";
import { addBodyNode, createEditorState, type EditorState } from "../model/editorState";

import { ConfigPanel } from "./ConfigPanel";

const POSITION = { x: 0, y: 0 };

function panel(node: ReturnType<typeof buildNode>, edges: never[] = []) {
  const onEdit = vi.fn<(change: (s: EditorState) => EditorState) => void>();
  render(
    <ConfigPanel
      node={node}
      onConfigChange={vi.fn()}
      onRename={vi.fn()}
      onDelete={vi.fn()}
      onEdit={onEdit}
      edges={edges}
    />,
  );
  return onEdit;
}

describe("Branch editor", () => {
  it("offers to switch a two-way Branch to ordered cases", async () => {
    const onEdit = panel(buildNode("condition.branch", "br", POSITION));

    await userEvent.click(screen.getByRole("button", { name: "Use ordered cases" }));

    expect(onEdit).toHaveBeenCalledTimes(1);
  });

  it("lists cases in order with a fixed else and lets the user add one", async () => {
    const node = {
      ...buildNode("condition.branch", "br", POSITION),
      config: {
        cases: [
          { name: "big", expression: "input.n > 5" },
          { name: "mid", expression: "input.n > 2" },
        ],
      },
    } as ReturnType<typeof buildNode>;
    const onEdit = panel(node);

    expect(screen.getByLabelText("Case 1 name")).toHaveValue("big");
    expect(screen.getByLabelText("Case 2 name")).toHaveValue("mid");
    expect(screen.getByText(/taken when no case is true/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Move case big up" })).toBeDisabled();

    await userEvent.click(screen.getByRole("button", { name: /Add case/ }));
    expect(onEdit).toHaveBeenCalledTimes(1);
  });
});

describe("Join editor", () => {
  it("only allows optional paths under the optional policy", () => {
    const node = buildNode("control.join", "j", POSITION);
    const edges = [{ id: "e1", source: "a", target: "j" }] as never[];
    panel(node, edges);

    expect(screen.getByLabelText("a: optional path")).toBeDisabled();
  });
});

describe("For-Each editor", () => {
  it("shows the body chain and lets the user add to it", async () => {
    let state: EditorState = createEditorState({
      schema_version: "1.0",
      nodes: [buildNode("control.for_each", "loop", POSITION)],
      edges: [],
    });
    state = addBodyNode(state, "loop", "action.transform");
    const node = state.document.graph.nodes[0];
    if (node === undefined) throw new Error("missing node");
    const onEdit = panel(node);

    expect(screen.getByRole("group", { name: "For-Each body" })).toBeInTheDocument();
    expect(screen.getByText(/1 of 20 nodes/)).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Transform" })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: /trigger/i })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /Add to body/ }));
    expect(onEdit).toHaveBeenCalledTimes(1);
  });
});
