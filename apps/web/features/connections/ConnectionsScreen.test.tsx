import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import {
  ConnectionsApiError,
  type Connection,
  type ConnectionsApi,
  type GoogleAppStatus,
} from "./api";
import { ConnectionsScreen } from "./ConnectionsScreen";

const MINE: Connection = {
  id: "c1",
  provider: "gmail",
  external_account_id: "alice@acme.com",
  status: "active",
  connected_by_id: "u1",
  mine: true,
  owner_email: null,
  last_checked_at: null,
  created_at: "2030-03-04T10:00:00Z",
};
const BOBS: Connection = {
  ...MINE,
  id: "c2",
  external_account_id: "bob@acme.com",
  connected_by_id: "u2",
  mine: false,
  owner_email: "bob-login@acme.com",
};
const CONFIGURED: GoogleAppStatus = {
  configured: true,
  source: "organization",
  can_manage: false,
  has_secret: true,
  client_id: null,
  public_base_url: null,
  redirect_uri: null,
  updated_at: null,
};

type FakeApi = ConnectionsApi & { [K in keyof ConnectionsApi]: ReturnType<typeof vi.fn> };

function fakeApi(
  over: Partial<{ mine: Connection[]; all: Connection[]; app: GoogleAppStatus }> = {},
): FakeApi {
  return {
    mine: vi.fn().mockResolvedValue(over.mine ?? [MINE]),
    all: vi.fn().mockResolvedValue(over.all ?? [MINE, BOBS]),
    startConnect: vi.fn().mockResolvedValue("https://accounts.google.test/auth"),
    disconnect: vi.fn().mockResolvedValue(undefined),
    googleApp: vi.fn().mockResolvedValue(over.app ?? CONFIGURED),
    saveGoogleApp: vi.fn().mockResolvedValue(CONFIGURED),
    removeGoogleApp: vi.fn().mockResolvedValue(undefined),
  };
}

describe("ConnectionsScreen: my connections", () => {
  it("lists my account, its status and the date it was connected", async () => {
    render(<ConnectionsScreen organizationId="org" role="editor" api={fakeApi()} />);

    const row = await screen.findByRole("listitem", { name: "alice@acme.com" });
    expect(within(row).getByText("Active")).toBeInTheDocument();
    expect(within(row).getByText(/Connected 2030-03-04/)).toBeInTheDocument();
  });

  it("sends the browser to Google when Connect Gmail is clicked", async () => {
    const api = fakeApi();
    const navigate = vi.fn();
    render(<ConnectionsScreen organizationId="org" role="editor" api={api} navigate={navigate} />);

    await userEvent.click(await screen.findByRole("button", { name: "Connect Gmail" }));

    expect(api.startConnect).toHaveBeenCalledWith("org", undefined);
    expect(navigate).toHaveBeenCalledWith("https://accounts.google.test/auth");
  });

  it("disables Connect Gmail with an explanation until an Admin configures the Google app", async () => {
    const api = fakeApi({ app: { ...CONFIGURED, configured: false, source: "none" } });
    render(<ConnectionsScreen organizationId="org" role="editor" api={api} />);

    expect(await screen.findByRole("button", { name: "Connect Gmail" })).toBeDisabled();
    expect(screen.getByRole("note")).toHaveTextContent(/an Admin must configure/i);
  });

  it("points an Admin to the Google app settings when it is not configured", async () => {
    const api = fakeApi({
      app: { ...CONFIGURED, configured: false, source: "none", can_manage: true },
    });
    render(<ConnectionsScreen organizationId="org" role="admin" api={api} />);

    expect(await screen.findByRole("note")).toHaveTextContent(/Settings: Google app/);
  });

  it("keeps Viewers from connecting", async () => {
    render(<ConnectionsScreen organizationId="org" role="viewer" api={fakeApi({ mine: [] })} />);

    expect(await screen.findByRole("button", { name: "Connect Gmail" })).toBeDisabled();
    expect(screen.getByText(/Viewers cannot connect/)).toBeInTheDocument();
  });

  it("disconnects only after a confirmation", async () => {
    const api = fakeApi();
    render(<ConnectionsScreen organizationId="org" role="editor" api={api} />);
    const row = await screen.findByRole("listitem", { name: "alice@acme.com" });

    await userEvent.click(within(row).getByRole("button", { name: "Disconnect" }));
    expect(api.disconnect).not.toHaveBeenCalled();
    await userEvent.click(within(row).getByRole("button", { name: "Confirm disconnect" }));

    await waitFor(() => {
      expect(api.disconnect).toHaveBeenCalledWith("org", "c1");
    });
  });

  it("offers Reconnect for an expired connection", async () => {
    const api = fakeApi({ mine: [{ ...MINE, status: "expired" }] });
    render(<ConnectionsScreen organizationId="org" role="editor" api={api} navigate={vi.fn()} />);

    await userEvent.click(await screen.findByRole("button", { name: "Reconnect" }));

    expect(api.startConnect).toHaveBeenCalledWith("org", "c1");
  });

  it("says why the Google redirect failed, in plain words", async () => {
    render(
      <ConnectionsScreen
        organizationId="org"
        role="editor"
        api={fakeApi()}
        error="access_denied"
      />,
    );

    expect(await screen.findByRole("alert")).toHaveTextContent(/did not give access/i);
  });

  it("confirms a successful connection", async () => {
    render(
      <ConnectionsScreen organizationId="org" role="editor" api={fakeApi()} connected="gmail" />,
    );

    expect(await screen.findByText("Gmail connected.")).toBeInTheDocument();
  });

  it("shows the server's explanation when connecting fails", async () => {
    const api = fakeApi();
    api.startConnect.mockRejectedValue(
      new ConnectionsApiError(503, "the Google app is not configured"),
    );
    render(<ConnectionsScreen organizationId="org" role="editor" api={api} />);

    await userEvent.click(await screen.findByRole("button", { name: "Connect Gmail" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("the Google app is not configured");
  });
});

describe("ConnectionsScreen: everyone's connections (Admin and Owner)", () => {
  it("shows no all-connections table to an Editor and never asks for it", async () => {
    const api = fakeApi();
    render(<ConnectionsScreen organizationId="org" role="editor" api={api} />);
    await screen.findByRole("listitem", { name: "alice@acme.com" });

    expect(screen.queryByRole("table", { name: "All connections" })).not.toBeInTheDocument();
    expect(api.all).not.toHaveBeenCalled();
  });

  it.each(["admin", "owner"])(
    "shows who owns each connection to a %s and lets them revoke",
    async (role) => {
      const api = fakeApi();
      render(<ConnectionsScreen organizationId="org" role={role} api={api} />);

      const table = await screen.findByRole("table", { name: "All connections" });
      expect(within(table).getByText("bob-login@acme.com")).toBeInTheDocument();
      expect(within(table).getByText("bob@acme.com")).toBeInTheDocument();
      expect(screen.getByText(/You cannot use or read it/)).toBeInTheDocument();

      await userEvent.click(
        within(table).getByRole("button", { name: "Revoke bob@acme.com of bob-login@acme.com" }),
      );

      await waitFor(() => {
        expect(api.disconnect).toHaveBeenCalledWith("org", "c2");
      });
    },
  );
});
