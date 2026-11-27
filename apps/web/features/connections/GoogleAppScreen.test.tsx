import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ConnectionsApiError, type ConnectionsApi, type GoogleAppStatus } from "./api";
import { GoogleAppScreen, previewRedirectUri } from "./GoogleAppScreen";

const SECRET = "GOCSPX-super-secret-value";
const NOT_CONFIGURED: GoogleAppStatus = {
  configured: false,
  source: "none",
  can_manage: true,
  has_secret: false,
  client_id: null,
  public_base_url: null,
  redirect_uri: null,
  updated_at: null,
};
const CONFIGURED: GoogleAppStatus = {
  configured: true,
  source: "organization",
  can_manage: true,
  has_secret: true,
  client_id: "acme.apps.googleusercontent.com",
  public_base_url: "https://flow.acme.com",
  redirect_uri: "https://flow.acme.com/api/integrations/gmail/callback",
  updated_at: "2030-01-01T00:00:00Z",
};

type FakeApi = ConnectionsApi & { [K in keyof ConnectionsApi]: ReturnType<typeof vi.fn> };

function fakeApi(status: GoogleAppStatus): FakeApi {
  return {
    mine: vi.fn().mockResolvedValue([]),
    all: vi.fn().mockResolvedValue([]),
    startConnect: vi.fn().mockResolvedValue(""),
    disconnect: vi.fn().mockResolvedValue(undefined),
    googleApp: vi.fn().mockResolvedValue(status),
    saveGoogleApp: vi.fn().mockResolvedValue(CONFIGURED),
    removeGoogleApp: vi.fn().mockResolvedValue(undefined),
  };
}

describe("previewRedirectUri", () => {
  it.each([
    ["https://flow.acme.com", "https://flow.acme.com/api/integrations/gmail/callback"],
    ["https://flow.acme.com/", "https://flow.acme.com/api/integrations/gmail/callback"],
    ["http://localhost:3000/x?y=1", "http://localhost:3000/api/integrations/gmail/callback"],
    ["nonsense", null],
    ["ftp://flow.acme.com", null],
  ])("%s -> %s", (input, expected) => {
    expect(previewRedirectUri(input)).toBe(expected);
  });
});

describe("GoogleAppScreen", () => {
  it("says it is not configured and members cannot connect yet", async () => {
    render(<GoogleAppScreen organizationId="org" role="admin" api={fakeApi(NOT_CONFIGURED)} />);

    expect(await screen.findByRole("status")).toHaveTextContent(/Not configured/);
  });

  it("shows the exact redirect URI derived from the public base URL while typing", async () => {
    render(
      <GoogleAppScreen
        organizationId="org"
        role="admin"
        api={fakeApi(NOT_CONFIGURED)}
        defaultOrigin="https://flow.acme.com"
      />,
    );

    expect(await screen.findByLabelText(/Redirect URI/)).toHaveValue(
      "https://flow.acme.com/api/integrations/gmail/callback",
    );
    const base = screen.getByLabelText("Public base URL");
    await userEvent.clear(base);
    await userEvent.type(base, "https://other.example.org/");

    expect(screen.getByLabelText(/Redirect URI/)).toHaveValue(
      "https://other.example.org/api/integrations/gmail/callback",
    );
  });

  it("lists the Google Console setup steps: Internal, gmail.readonly, redirect URI", async () => {
    render(<GoogleAppScreen organizationId="org" role="admin" api={fakeApi(NOT_CONFIGURED)} />);

    const steps = await screen.findByRole("list", { name: "Google Console setup" });
    expect(steps).toHaveTextContent(/Internal/);
    expect(steps).toHaveTextContent("gmail.readonly");
    expect(steps).toHaveTextContent(/Authorized redirect URIs/);
  });

  it("sends the client secret once and clears it; it is never shown back", async () => {
    const api = fakeApi(NOT_CONFIGURED);
    render(
      <GoogleAppScreen
        organizationId="org"
        role="owner"
        api={api}
        defaultOrigin="https://flow.acme.com"
      />,
    );

    await userEvent.type(
      await screen.findByLabelText("Client ID"),
      "acme.apps.googleusercontent.com",
    );
    const secret = screen.getByLabelText("Client secret");
    expect(secret).toHaveAttribute("type", "password");
    await userEvent.type(secret, SECRET);
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(api.saveGoogleApp).toHaveBeenCalledWith("org", {
        client_id: "acme.apps.googleusercontent.com",
        public_base_url: "https://flow.acme.com",
        client_secret: SECRET,
      });
    });
    expect(screen.getByLabelText("Client secret")).toHaveValue("");
    expect(document.body.innerHTML).not.toContain(SECRET);
    expect(await screen.findByText("Saved.")).toBeInTheDocument();
  });

  it("keeps the saved secret when the field is left empty", async () => {
    const api = fakeApi(CONFIGURED);
    render(<GoogleAppScreen organizationId="org" role="admin" api={api} />);

    expect(await screen.findByLabelText("Client ID")).toHaveValue(
      "acme.apps.googleusercontent.com",
    );
    expect(screen.getByLabelText("Client secret")).not.toBeRequired();
    expect(screen.getByLabelText("Client secret")).toHaveAttribute(
      "placeholder",
      expect.stringMatching(/Secret saved/),
    );
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(api.saveGoogleApp).toHaveBeenCalledWith("org", {
        client_id: "acme.apps.googleusercontent.com",
        public_base_url: "https://flow.acme.com",
      });
    });
  });

  it("shows the server's explanation without the secret when saving fails", async () => {
    const api = fakeApi(NOT_CONFIGURED);
    api.saveGoogleApp.mockRejectedValue(
      new ConnectionsApiError(422, "public_base_url must use https"),
    );
    render(
      <GoogleAppScreen
        organizationId="org"
        role="admin"
        api={api}
        defaultOrigin="https://x.test"
      />,
    );
    await userEvent.type(await screen.findByLabelText("Client ID"), "id");
    await userEvent.type(screen.getByLabelText("Client secret"), SECRET);
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("public_base_url must use https");
    expect(alert).not.toHaveTextContent(SECRET);
  });

  it("removes the Google app only after a confirmation", async () => {
    const api = fakeApi(CONFIGURED);
    render(<GoogleAppScreen organizationId="org" role="admin" api={api} />);

    await userEvent.click(await screen.findByRole("button", { name: "Remove Google app" }));
    expect(api.removeGoogleApp).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Confirm remove" }));

    await waitFor(() => {
      expect(api.removeGoogleApp).toHaveBeenCalledWith("org");
    });
  });

  it("is read-only for an Editor: no form, just whether it is configured", async () => {
    render(
      <GoogleAppScreen
        organizationId="org"
        role="editor"
        api={fakeApi({ ...CONFIGURED, can_manage: false, client_id: null })}
      />,
    );

    expect(await screen.findByText(/Only Admins and Owners/)).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Google app" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Client secret")).not.toBeInTheDocument();
  });

  it("explains a configuration that comes from environment variables", async () => {
    render(
      <GoogleAppScreen
        organizationId="org"
        role="admin"
        api={fakeApi({ ...NOT_CONFIGURED, configured: true, source: "environment" })}
      />,
    );

    expect(await screen.findByRole("status")).toHaveTextContent(/environment variables/);
  });
});
