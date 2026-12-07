import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { MembersApiError, type Invitation, type Member, type MembersApi } from "./api";
import { MembersScreen } from "./MembersScreen";

const ME = "u-owner";
const MEMBERS: Member[] = [
  {
    user_id: ME,
    email: "owner@example.com",
    display_name: "Olive Owner",
    role: "owner",
    joined_at: "2026-10-01T09:00:00Z",
  },
  {
    user_id: "u-admin",
    email: "admin@example.com",
    display_name: "Ada Admin",
    role: "admin",
    joined_at: "2026-10-02T09:00:00Z",
  },
  {
    user_id: "u-editor",
    email: "editor@example.com",
    display_name: "",
    role: "editor",
    joined_at: "2026-10-03T09:00:00Z",
  },
];
const INVITATION: Invitation = {
  id: "inv-1",
  email: "new@example.com",
  role: "viewer",
  expires_at: "2026-12-14T09:00:00Z",
};

type FakeApi = MembersApi & { [K in keyof MembersApi]: ReturnType<typeof vi.fn> };

function fakeApi(overrides: Partial<FakeApi> = {}): FakeApi {
  return {
    listMembers: vi.fn().mockResolvedValue(MEMBERS),
    listInvitations: vi.fn().mockResolvedValue([INVITATION]),
    invite: vi.fn().mockImplementation((_org: string, email: string, role: string) =>
      Promise.resolve({
        id: "inv-2",
        email,
        role,
        expires_at: "2026-12-14T09:00:00Z",
        token: "tok-abc",
      }),
    ),
    revokeInvitation: vi.fn().mockResolvedValue(undefined),
    changeRole: vi.fn().mockResolvedValue(undefined),
    removeMember: vi.fn().mockResolvedValue(undefined),
    ...overrides,
  };
}

function renderScreen(role: string, api: FakeApi = fakeApi(), userId = ME) {
  render(
    <MembersScreen
      organizationId="org"
      role={role}
      userId={userId}
      api={api}
      origin="https://app.test"
    />,
  );
  return api;
}

describe("MembersScreen", () => {
  it("lists members with name or email, role and the date they joined", async () => {
    renderScreen("owner");

    const row = await screen.findByRole("row", { name: /Ada Admin/ });
    expect(within(row).getByText("admin@example.com")).toBeInTheDocument();
    expect(within(row).getByText("2026-10-02")).toBeInTheDocument();
    // A member without a display name is shown by email.
    expect(screen.getByRole("row", { name: /editor@example.com/ })).toBeInTheDocument();
    expect(screen.getByRole("row", { name: /Olive Owner/ })).toHaveTextContent(/you/i);
  });

  it("is read-only for an Editor: no invite form, no role controls, no invitations", async () => {
    const api = renderScreen("editor", fakeApi(), "u-editor");

    await screen.findByRole("row", { name: /Ada Admin/ });
    expect(screen.queryByRole("button", { name: /invite/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /remove/i })).not.toBeInTheDocument();
    expect(api.listInvitations).not.toHaveBeenCalled();
    expect(screen.getByText(/only owners and admins/i)).toBeInTheDocument();
  });

  it("lets an Admin manage Editors and Viewers but not Admins or Owners", async () => {
    renderScreen("admin", fakeApi(), "u-admin");

    const editor = await screen.findByRole("row", { name: /editor@example.com/ });
    const select = within(editor).getByRole("combobox", { name: /role/i });
    const options = within(select)
      .getAllByRole("option")
      .map((o) => o.textContent);
    expect(options).toEqual(["Editor", "Viewer"]);
    expect(
      within(screen.getByRole("row", { name: /Olive Owner/ })).queryByRole("combobox"),
    ).not.toBeInTheDocument();
    expect(
      within(screen.getByRole("row", { name: /Ada Admin/ })).queryByRole("combobox"),
    ).not.toBeInTheDocument();
  });

  it("changes a role after confirmation", async () => {
    const api = renderScreen("owner");
    const user = userEvent.setup();

    const row = await screen.findByRole("row", { name: /editor@example.com/ });
    await user.selectOptions(within(row).getByRole("combobox", { name: /role/i }), "viewer");
    expect(api.changeRole).not.toHaveBeenCalled();
    const confirm = screen.getByRole("group", { name: /change role/i });
    await user.click(within(confirm).getByRole("button", { name: /change role/i }));

    await waitFor(() => {
      expect(api.changeRole).toHaveBeenCalledWith("org", "u-editor", "viewer");
    });
    expect(within(row).getByRole("combobox", { name: /role/i })).toHaveValue("viewer");
  });

  it("explains the last-owner rule when the API refuses a demotion", async () => {
    const api = fakeApi({
      changeRole: vi
        .fn()
        .mockRejectedValue(
          new MembersApiError(409, "an organization must keep at least one owner", "last_owner"),
        ),
    });
    renderScreen("owner", api);
    const user = userEvent.setup();

    const row = await screen.findByRole("row", { name: /Olive Owner/ });
    await user.selectOptions(within(row).getByRole("combobox", { name: /role/i }), "admin");
    await user.click(screen.getByRole("button", { name: /change role/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/at least one owner/i);
    expect(within(row).getByRole("combobox", { name: /role/i })).toHaveValue("owner");
  });

  it("removes a member after confirmation, and cancel keeps them", async () => {
    const api = renderScreen("owner");
    const user = userEvent.setup();

    const row = await screen.findByRole("row", { name: /Ada Admin/ });
    await user.click(within(row).getByRole("button", { name: /remove/i }));
    await user.click(screen.getByRole("button", { name: /cancel/i }));
    expect(api.removeMember).not.toHaveBeenCalled();

    await user.click(within(row).getByRole("button", { name: /remove/i }));
    const confirm = screen.getByRole("group", { name: /remove/i });
    await user.click(within(confirm).getByRole("button", { name: /^remove$/i }));

    await waitFor(() => {
      expect(api.removeMember).toHaveBeenCalledWith("org", "u-admin");
    });
    await waitFor(() => {
      expect(screen.queryByRole("row", { name: /Ada Admin/ })).not.toBeInTheDocument();
    });
  });

  it("invites by email and shows the invite link to copy", async () => {
    const api = renderScreen("owner");
    const user = userEvent.setup();

    await user.type(await screen.findByLabelText(/email/i), "  sam@example.com ");
    await user.selectOptions(screen.getByLabelText(/^role$/i), "editor");
    await user.click(screen.getByRole("button", { name: /send invite|invite/i }));

    await waitFor(() => {
      expect(api.invite).toHaveBeenCalledWith("org", "sam@example.com", "editor");
    });
    const link = await screen.findByRole("textbox", { name: /invite link/i });
    expect(link).toHaveValue("https://app.test/invite?token=tok-abc");
    expect(screen.getByRole("button", { name: /copy/i })).toBeInTheDocument();
    expect(await screen.findByRole("row", { name: /sam@example.com/ })).toBeInTheDocument();
  });

  it("offers Admin as an invite role only to an Owner", async () => {
    renderScreen("admin", fakeApi(), "u-admin");

    const select = await screen.findByLabelText(/^role$/i);
    const options = within(select)
      .getAllByRole("option")
      .map((o) => o.textContent);
    expect(options).toEqual(["Editor", "Viewer"]);
  });

  it("says when the invited person is already a member", async () => {
    const api = fakeApi({
      invite: vi
        .fn()
        .mockRejectedValue(new MembersApiError(409, "already a member", "already_member")),
    });
    renderScreen("owner", api);
    const user = userEvent.setup();

    await user.type(await screen.findByLabelText(/email/i), "admin@example.com");
    await user.click(screen.getByRole("button", { name: /send invite|invite/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/already a member/i);
  });

  it("lists pending invitations and revokes one", async () => {
    const api = renderScreen("owner");
    const user = userEvent.setup();

    const row = await screen.findByRole("row", { name: /new@example.com/ });
    expect(row).toHaveTextContent(/viewer/i);
    await user.click(within(row).getByRole("button", { name: /revoke/i }));

    await waitFor(() => {
      expect(api.revokeInvitation).toHaveBeenCalledWith("org", "inv-1");
    });
    await waitFor(() => {
      expect(screen.queryByRole("row", { name: /new@example.com/ })).not.toBeInTheDocument();
    });
  });

  it("shows a retry when the members cannot be loaded", async () => {
    const api = fakeApi({
      listMembers: vi
        .fn()
        .mockRejectedValueOnce(new MembersApiError(500, "boom"))
        .mockResolvedValue(MEMBERS),
    });
    renderScreen("owner", api);
    const user = userEvent.setup();

    expect(await screen.findByRole("alert")).toHaveTextContent(/could not load/i);
    await user.click(screen.getByRole("button", { name: /try again/i }));
    expect(await screen.findByRole("row", { name: /Ada Admin/ })).toBeInTheDocument();
  });
});

describe("describeMembersError", () => {
  it("turns API refusals into plain language", async () => {
    const { describeMembersError } = await import("./MembersScreen");
    expect(describeMembersError(new MembersApiError(409, "x", "last_owner"))).toMatch(
      /at least one owner/i,
    );
    expect(describeMembersError(new MembersApiError(403, "forbidden"))).toMatch(/owner/i);
    expect(describeMembersError(new MembersApiError(404, "not found"))).toMatch(/no longer/i);
    expect(describeMembersError(new Error("x"))).toMatch(/try again/i);
  });
});
