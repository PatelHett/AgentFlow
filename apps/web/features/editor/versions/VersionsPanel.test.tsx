import type { WorkflowGraph } from "@agentflow/workflow-schema";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { WorkflowVersionDto, WorkflowVersionSummary } from "@/lib/apiClient";

import { buildNode } from "../model/catalog";
import { VersionsPanel } from "./VersionsPanel";

const NOW = Date.parse("2026-12-07T12:00:00Z");

const summary = (n: number, name: string | null = "Ana"): WorkflowVersionSummary => ({
  id: `v${String(n)}`,
  workflow_id: "w1",
  version_number: n,
  created_at: new Date(NOW - n * 60_000).toISOString(),
  created_by_id: "u1",
  created_by_name: name,
});

function graphV1(): WorkflowGraph {
  return {
    schema_version: "1.0",
    nodes: [
      buildNode("trigger.manual", "start", { x: 0, y: 0 }),
      {
        ...buildNode("action.http", "call", { x: 200, y: 0 }),
        config: { method: "GET", url: "https://a.example" },
      },
    ],
    edges: [{ id: "edge_1", source: "start", target: "call", source_handle: null }],
  } as WorkflowGraph;
}

function graphV2(): WorkflowGraph {
  const v1 = graphV1();
  return {
    ...v1,
    nodes: [
      v1.nodes[0],
      { ...v1.nodes[1], config: { method: "GET", url: "https://b.example" } },
      { ...buildNode("action.transform", "shape", { x: 400, y: 0 }), config: { expression: "1" } },
    ],
  } as WorkflowGraph;
}

const definitions: Record<number, unknown> = { 1: graphV1(), 2: graphV2(), 3: { nodes: "nope" } };

function setup(options: { dirty?: boolean; current?: number | null } = {}) {
  const list = vi.fn(() => Promise.resolve([summary(1), summary(2), summary(3, null)]));
  const get = vi.fn((_o: string, _w: string, n: number): Promise<WorkflowVersionDto> =>
    Promise.resolve({ ...summary(n), definition: definitions[n] }),
  );
  const onRestore = vi.fn();
  render(
    <VersionsPanel
      organizationId="o1"
      workflowId="w1"
      currentVersion={options.current === undefined ? 3 : options.current}
      dirty={options.dirty ?? false}
      onRestore={onRestore}
      api={{ list, get }}
      now={() => NOW}
    />,
  );
  return { list, get, onRestore };
}

describe("VersionsPanel", () => {
  it("lists the versions newest first, marking the current one and who saved each", async () => {
    setup();

    const rows = await screen.findAllByRole("listitem");
    expect(rows.map((r) => within(r).getByRole("heading").textContent)).toEqual([
      "Version 3Current",
      "Version 2",
      "Version 1",
    ]);
    expect(rows[1]).toHaveTextContent("2 min ago by Ana");
    expect(rows[0]).not.toHaveTextContent(" by ");
  });

  it("compares two selected versions: steps added, config before and after, older first", async () => {
    const user = userEvent.setup();
    setup();

    await user.click(await screen.findByRole("checkbox", { name: "Compare version 2" }));
    await user.click(screen.getByRole("checkbox", { name: "Compare version 1" }));

    const diff = await screen.findByRole("region", { name: "Changes from version 1 to version 2" });
    expect(diff).toHaveTextContent("1 step added, 0 removed, 1 changed");
    expect(diff).toHaveTextContent("Steps added");
    expect(diff).toHaveTextContent("(action.transform)");
    expect(diff).toHaveTextContent("url");
    expect(diff).toHaveTextContent("https://a.example");
    expect(diff).toHaveTextContent("https://b.example");
  });

  it("keeps at most two versions selected", async () => {
    const user = userEvent.setup();
    setup();

    await user.click(await screen.findByRole("checkbox", { name: "Compare version 1" }));
    await user.click(screen.getByRole("checkbox", { name: "Compare version 2" }));
    await user.click(screen.getByRole("checkbox", { name: "Compare version 3" }));

    expect(screen.getByRole("checkbox", { name: "Compare version 1" })).not.toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Compare version 2" })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Compare version 3" })).toBeChecked();
  });

  it("restores a version at once when the canvas has no unsaved edits", async () => {
    const user = userEvent.setup();
    const { onRestore } = setup();

    await user.click(await screen.findByRole("button", { name: "Restore version 1" }));

    await waitFor(() => {
      expect(onRestore).toHaveBeenCalledWith(graphV1(), 1);
    });
  });

  it("asks first when the canvas has unsaved edits", async () => {
    const user = userEvent.setup();
    const { onRestore, get } = setup({ dirty: true });

    await user.click(await screen.findByRole("button", { name: "Restore version 2" }));
    const ask = screen.getByRole("alertdialog");
    expect(ask).toHaveTextContent("unsaved");
    await user.click(within(ask).getByRole("button", { name: "Cancel" }));
    expect(onRestore).not.toHaveBeenCalled();
    expect(get).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Restore version 2" }));
    await user.click(screen.getByRole("button", { name: "Restore anyway" }));
    await waitFor(() => {
      expect(onRestore).toHaveBeenCalledWith(graphV2(), 2);
    });
  });

  it("explains when a version cannot be opened instead of restoring it", async () => {
    const user = userEvent.setup();
    const { onRestore } = setup({ current: 1 });

    await user.click(await screen.findByRole("button", { name: "Restore version 3" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Version 3");
    expect(onRestore).not.toHaveBeenCalled();
  });

  it("says when there is nothing saved yet", async () => {
    render(
      <VersionsPanel
        organizationId="o1"
        workflowId="w1"
        currentVersion={null}
        dirty={false}
        onRestore={vi.fn()}
        api={{ list: () => Promise.resolve([]), get: vi.fn() }}
      />,
    );
    expect(await screen.findByText(/No saved versions yet/)).toBeInTheDocument();
  });
});
