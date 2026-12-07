import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { AppSidebar, type SidebarUser } from "./app-sidebar";

const USER: SidebarUser = {
  name: "Olivia Owner",
  email: "owner@agentflow.dev",
  role: "owner",
  organizationName: "Acme",
  organizationId: "org-1",
};

const renderSidebar = (pathname: string, user: SidebarUser | null = USER, onSignOut = vi.fn()) =>
  render(<AppSidebar pathname={pathname} user={user} onSignOut={onSignOut} />);

describe("AppSidebar", () => {
  it("groups the pages under Build, Monitor and Settings", () => {
    renderSidebar("/workflows");
    const nav = screen.getByRole("navigation", { name: "Main" });
    for (const group of ["Build", "Monitor", "Settings"]) {
      expect(within(nav).getByText(group)).toBeInTheDocument();
    }
    for (const name of [
      "Workflows",
      "Agents",
      "Templates",
      "Import",
      "Executions",
      "LLM providers",
      "Gmail connections",
      "Google app",
      "Memory",
      "Members",
    ]) {
      expect(within(nav).getByRole("link", { name })).toBeInTheDocument();
    }
    expect(within(nav).getByRole("link", { name: "Executions" })).toHaveAttribute(
      "href",
      "/executions/org-1",
    );
    expect(within(nav).getByRole("link", { name: "Members" })).toHaveAttribute(
      "href",
      "/settings/members",
    );
  });

  it("lists Dashboard under Monitor, above Executions", () => {
    renderSidebar("/dashboard");
    const nav = screen.getByRole("navigation", { name: "Main" });
    const links = within(nav)
      .getAllByRole("link")
      .map((l) => l.textContent);
    expect(within(nav).getByRole("link", { name: "Dashboard" })).toHaveAttribute(
      "href",
      "/dashboard",
    );
    expect(within(nav).getByRole("link", { name: "Dashboard" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(links.indexOf("Dashboard")).toBe(links.indexOf("Executions") - 1);
  });

  it("marks the current page, including its child pages", () => {
    renderSidebar("/agents/org-1/agent-9");
    expect(screen.getByRole("link", { name: "Agents" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("link", { name: "Workflows" })).not.toHaveAttribute("aria-current");
  });

  it("links Approvals under Monitor for people who may see them", () => {
    renderSidebar("/approvals");
    const link = screen.getByRole("link", { name: /Approvals/ });
    expect(link).toHaveAttribute("href", "/approvals");
    expect(link).toHaveAttribute("aria-current", "page");
  });

  it("leaves out Approvals for a viewer, whose role cannot see them", () => {
    renderSidebar("/workflows", { ...USER, role: "viewer" });
    expect(screen.queryByRole("link", { name: /Approvals/ })).toBeNull();
  });

  it("leaves out Executions until the organization is known", () => {
    renderSidebar("/workflows", null);
    expect(screen.queryByRole("link", { name: "Executions" })).toBeNull();
  });

  it("shows who is signed in, with their role, and signs out", async () => {
    const onSignOut = vi.fn();
    renderSidebar("/workflows", USER, onSignOut);
    expect(screen.getByText("Olivia Owner")).toBeInTheDocument();
    expect(screen.getByText("Owner")).toBeInTheDocument();
    expect(screen.getByText("Acme")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(onSignOut).toHaveBeenCalledOnce();
  });

  it("has the theme switch in its footer", () => {
    renderSidebar("/workflows");
    expect(screen.getByRole("radiogroup", { name: "Theme" })).toBeInTheDocument();
  });

  it("on narrow screens the menu button opens and closes the navigation", async () => {
    renderSidebar("/workflows");
    const toggle = screen.getByRole("button", { name: "Open menu" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(toggle);
    expect(screen.getByRole("button", { name: "Close menu" })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
  });

  it("closes the narrow-screen menu after a page is chosen", async () => {
    renderSidebar("/workflows");
    await userEvent.click(screen.getByRole("button", { name: "Open menu" }));
    const agents = screen.getByRole("link", { name: "Agents" });
    agents.addEventListener("click", (event) => {
      event.preventDefault(); // jsdom cannot navigate
    });
    await userEvent.click(agents);
    expect(screen.getByRole("button", { name: "Open menu" })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
  });
});
