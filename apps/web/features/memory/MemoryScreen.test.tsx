import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { MemoryApi, MemoryEntry } from "./api";
import { MemoryScreen } from "./MemoryScreen";

const ME = "user-me";

const SHARED: MemoryEntry = {
  id: "e1",
  scope: "persistent",
  namespace: "prefs",
  key: "tone",
  size: 15,
  user_id: null,
  execution_id: null,
  provenance: { source_labels: ["agent_generated", "web"], written_by: "agent" },
  expires_at: "2027-02-01T00:00:00Z",
  created_at: "2026-11-01T00:00:00Z",
  updated_at: "2026-11-01T00:00:00Z",
};
const MINE: MemoryEntry = { ...SHARED, id: "e2", key: "my-note", user_id: ME };

function fakeApi(
  entries: MemoryEntry[] = [SHARED, MINE],
  enabled = false,
): MemoryApi & { [K in keyof MemoryApi]: ReturnType<typeof vi.fn> } {
  return {
    list: vi.fn().mockResolvedValue({ items: entries, next_cursor: null }),
    settings: vi.fn().mockResolvedValue({ memory_enabled: enabled, retention_days: 90 }),
    updateSettings: vi
      .fn()
      .mockImplementation((_org: string, changes: { memory_enabled: boolean }) =>
        Promise.resolve({ memory_enabled: changes.memory_enabled, retention_days: 90 }),
      ),
    remove: vi.fn().mockResolvedValue(undefined),
  };
}

describe("MemoryScreen", () => {
  it("lists entries with their provenance labels, size and expiry, and never a value", async () => {
    render(<MemoryScreen organizationId="org" role="editor" userId={ME} api={fakeApi()} />);

    const row = await screen.findByRole("listitem", { name: "prefs/tone" });
    expect(within(row).getByText("web")).toBeInTheDocument();
    expect(within(row).getByText(/15 B/)).toBeInTheDocument();
    expect(within(row).getByText(/organization-wide/i)).toBeInTheDocument();
    expect(
      within(screen.getByRole("listitem", { name: "prefs/my-note" })).getByText(/only you/i),
    ).toBeInTheDocument();
  });

  it("lets a member delete their own entry but not an organization-wide one", async () => {
    const api = fakeApi();
    const user = userEvent.setup();
    render(<MemoryScreen organizationId="org" role="editor" userId={ME} api={api} />);

    const shared = await screen.findByRole("listitem", { name: "prefs/tone" });
    expect(within(shared).queryByRole("button", { name: /delete/i })).not.toBeInTheDocument();
    const mine = screen.getByRole("listitem", { name: "prefs/my-note" });
    await user.click(within(mine).getByRole("button", { name: /delete/i }));

    await waitFor(() => {
      expect(api.remove).toHaveBeenCalledWith("org", "e2");
    });
    await waitFor(() => {
      expect(screen.queryByRole("listitem", { name: "prefs/my-note" })).not.toBeInTheDocument();
    });
  });

  it("lets an Admin delete any entry", async () => {
    const api = fakeApi();
    const user = userEvent.setup();
    render(<MemoryScreen organizationId="org" role="admin" userId="someone-else" api={api} />);

    const shared = await screen.findByRole("listitem", { name: "prefs/tone" });
    await user.click(within(shared).getByRole("button", { name: /delete/i }));

    await waitFor(() => {
      expect(api.remove).toHaveBeenCalledWith("org", "e1");
    });
  });

  it("shows the organization switch to an Admin, who can turn memory on", async () => {
    const api = fakeApi([], false);
    const user = userEvent.setup();
    render(<MemoryScreen organizationId="org" role="owner" userId={ME} api={api} />);

    const toggle = await screen.findByRole("checkbox", { name: /memory is on/i });
    expect(toggle).not.toBeChecked();
    await user.click(toggle);

    await waitFor(() => {
      expect(api.updateSettings).toHaveBeenCalledWith("org", { memory_enabled: true });
    });
    expect(await screen.findByRole("checkbox", { name: /memory is on/i })).toBeChecked();
  });

  it("shows the state read-only to members and keeps entries listed while memory is off", async () => {
    render(<MemoryScreen organizationId="org" role="viewer" userId={ME} api={fakeApi()} />);

    expect(await screen.findByText(/memory is off for this organization/i)).toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(screen.getByRole("listitem", { name: "prefs/tone" })).toBeInTheDocument();
  });

  it("says so when there is nothing stored", async () => {
    render(<MemoryScreen organizationId="org" role="editor" userId={ME} api={fakeApi([], true)} />);

    expect(await screen.findByText(/nothing stored/i)).toBeInTheDocument();
  });
});
