import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { newSettings } from "../model";
import type { AgentVersionDto } from "../agentApi";
import { VersionHistory } from "./VersionHistory";

const version = (n: number, diff: string | null, note: string | null): AgentVersionDto => ({
  id: `id-${String(n)}`,
  agent_id: "a",
  version: n,
  config: newSettings("a"),
  published_by_id: "11111111-2222-3333-4444-555555555555",
  change_note: note,
  created_at: "2030-01-01T10:00:00Z",
  prompt_diff: diff,
});

describe("VersionHistory", () => {
  it("lists versions with author, change note and the system prompt diff", () => {
    render(
      <VersionHistory
        versions={[version(2, "-old\n+new", "Tighter prompt"), version(1, null, null)]}
        canWrite
        busy={false}
        onRestore={vi.fn()}
      />,
    );

    expect(screen.getByText("Tighter prompt")).toBeInTheDocument();
    expect(screen.getByLabelText("System prompt changes in version 2")).toHaveTextContent("+new");
    expect(screen.getAllByText(/by 11111111/)).toHaveLength(2);
  });

  it("renders a prompt as plain text, never as HTML", () => {
    render(
      <VersionHistory
        versions={[version(2, "+<img src=x onerror=alert(1)>", null)]}
        canWrite
        busy={false}
        onRestore={vi.fn()}
      />,
    );

    expect(document.querySelector("img")).toBeNull();
    expect(screen.getByLabelText(/System prompt changes/)).toHaveTextContent("<img src=x");
  });

  it("restores a chosen version", async () => {
    const onRestore = vi.fn();
    render(
      <VersionHistory
        versions={[version(2, null, null), version(1, null, null)]}
        canWrite
        busy={false}
        onRestore={onRestore}
      />,
    );

    await userEvent.setup().click(screen.getByRole("button", { name: "Restore version 1" }));

    expect(onRestore).toHaveBeenCalledWith(1);
  });

  it("offers no Restore to a Viewer", () => {
    render(
      <VersionHistory
        versions={[version(1, null, null)]}
        canWrite={false}
        busy={false}
        onRestore={vi.fn()}
      />,
    );

    expect(screen.queryByRole("button", { name: /Restore/ })).not.toBeInTheDocument();
  });

  it("says when nothing is published", () => {
    render(<VersionHistory versions={[]} canWrite busy={false} onRestore={vi.fn()} />);

    expect(screen.getByText("Nothing published yet.")).toBeInTheDocument();
  });
});
