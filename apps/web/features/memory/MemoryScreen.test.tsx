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
    get: vi.fn().mockImplementation((_org: string, id: string) =>
      Promise.resolve({
        ...(entries.find((e) => e.id === id) ?? SHARED),
        value: '{"tone":"<b>friendly</b>","length":2}',
      }),
    ),
  };
}

const EXECUTION = "aaaaaaaa-aaaa-4aaa-8aaa-000000000001";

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

describe("MemoryScreen contents", () => {
  const WITH_RUN: MemoryEntry = {
    ...SHARED,
    id: "e3",
    namespace: "chief-of-staff",
    key: "people",
    execution_id: EXECUTION,
    updated_at: "2026-12-02T09:30:00Z",
  };

  it("fetches an entry's value once and shows it pretty-printed as plain text", async () => {
    const api = fakeApi([WITH_RUN]);
    const user = userEvent.setup();
    render(<MemoryScreen organizationId="org" role="editor" userId={ME} api={api} />);

    const row = await screen.findByRole("listitem", { name: "chief-of-staff/people" });
    await user.click(within(row).getByRole("button", { name: "Show contents" }));

    const value = await within(row).findByLabelText("Contents of chief-of-staff/people");
    expect(api.get).toHaveBeenCalledWith("org", "e3");
    // JSON is indented, and markup stays text: no element is created from the note.
    expect(value.textContent).toBe('{\n  "tone": "<b>friendly</b>",\n  "length": 2\n}');
    expect(value.querySelector("b")).toBeNull();

    await user.click(within(row).getByRole("button", { name: "Hide contents" }));
    expect(within(row).queryByLabelText("Contents of chief-of-staff/people")).toBeNull();
    await user.click(within(row).getByRole("button", { name: "Show contents" }));
    expect(await within(row).findByLabelText("Contents of chief-of-staff/people")).toBeVisible();
    expect(api.get).toHaveBeenCalledTimes(1);
  });

  it("shows a non-JSON value exactly as stored", async () => {
    const api = fakeApi([WITH_RUN]);
    api.get.mockResolvedValue({ ...WITH_RUN, value: "Ada prefers mornings.\n<script>x</script>" });
    const user = userEvent.setup();
    render(<MemoryScreen organizationId="org" role="editor" userId={ME} api={api} />);

    const row = await screen.findByRole("listitem", { name: "chief-of-staff/people" });
    await user.click(within(row).getByRole("button", { name: "Show contents" }));
    const value = await within(row).findByLabelText("Contents of chief-of-staff/people");
    expect(value.textContent).toBe("Ada prefers mornings.\n<script>x</script>");
    expect(value.querySelector("script")).toBeNull();
  });

  it("says who wrote it, when, and links to the run that wrote it", async () => {
    const user = userEvent.setup();
    render(
      <MemoryScreen organizationId="org" role="editor" userId={ME} api={fakeApi([WITH_RUN])} />,
    );

    const row = await screen.findByRole("listitem", { name: "chief-of-staff/people" });
    await user.click(within(row).getByRole("button", { name: "Show contents" }));
    await within(row).findByLabelText("Contents of chief-of-staff/people");

    expect(within(row).getByText(/Written by agent/)).toBeInTheDocument();
    expect(within(row).getByText(/2026-12-02/)).toBeInTheDocument();
    expect(within(row).getByRole("link", { name: /View the run/ })).toHaveAttribute(
      "href",
      `/executions/org/${EXECUTION}`,
    );
  });

  it("shows placeholders while loading, and an error with Try again", async () => {
    const api = fakeApi([WITH_RUN]);
    let fail: (reason: unknown) => void = () => undefined;
    api.get.mockReturnValueOnce(
      new Promise((_resolve, reject) => {
        fail = reject;
      }),
    );
    const user = userEvent.setup();
    render(<MemoryScreen organizationId="org" role="editor" userId={ME} api={api} />);

    const row = await screen.findByRole("listitem", { name: "chief-of-staff/people" });
    await user.click(within(row).getByRole("button", { name: "Show contents" }));
    expect(row.querySelector("[aria-busy='true']")).not.toBeNull();

    fail(new Error("offline"));
    const alert = await within(row).findByRole("alert");
    expect(alert).toHaveTextContent(/could not be loaded/i);
    await user.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await within(row).findByLabelText("Contents of chief-of-staff/people")).toBeVisible();
    expect(api.get).toHaveBeenCalledTimes(2);
  });

  it("groups entries under a heading per namespace", async () => {
    render(
      <MemoryScreen
        organizationId="org"
        role="editor"
        userId={ME}
        api={fakeApi([SHARED, WITH_RUN, MINE])}
      />,
    );

    const group = await screen.findByRole("region", { name: "chief-of-staff" });
    expect(within(group).getByRole("heading", { name: "chief-of-staff" })).toBeInTheDocument();
    expect(within(group).getAllByRole("listitem")).toHaveLength(1);
    const prefs = screen.getByRole("region", { name: "prefs" });
    expect(within(prefs).getAllByRole("listitem")).toHaveLength(2);
  });

  it("offers a search box once there are more than five entries", async () => {
    const many = ["a", "b", "c", "d", "e", "f"].map((key, i) => ({
      ...SHARED,
      id: `m${String(i)}`,
      key,
    }));
    const user = userEvent.setup();
    render(
      <MemoryScreen
        organizationId="org"
        role="editor"
        userId={ME}
        api={fakeApi([...many, WITH_RUN])}
      />,
    );

    const search = await screen.findByRole("searchbox", { name: "Search memory" });
    await user.type(search, "people");
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
    expect(screen.queryByRole("region", { name: "prefs" })).toBeNull();
  });

  it("has no search box for a short list", async () => {
    render(<MemoryScreen organizationId="org" role="editor" userId={ME} api={fakeApi()} />);
    await screen.findByRole("listitem", { name: "prefs/tone" });
    expect(screen.queryByRole("searchbox")).toBeNull();
  });
});
