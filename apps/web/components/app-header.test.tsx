import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { AppHeader } from "./app-header";

describe("AppHeader", () => {
  it("links home through the product mark and shows the breadcrumb trail", () => {
    render(
      <AppHeader
        crumbs={[{ label: "Workflows", href: "/workflows" }, { label: "Nightly sync" }]}
        actions={<button type="button">Save</button>}
      />,
    );
    expect(screen.getByRole("link", { name: "AgentFlow home" })).toHaveAttribute(
      "href",
      "/workflows",
    );
    const trail = screen.getByRole("navigation", { name: "Breadcrumb" });
    expect(within(trail).getByRole("link", { name: "Workflows" })).toHaveAttribute(
      "href",
      "/workflows",
    );
    // The last crumb is the current page: plain text, marked as current.
    const current = within(trail).getByText("Nightly sync");
    expect(current.closest("a")).toBeNull();
    expect(current).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("button", { name: "Save" })).toBeInTheDocument();
  });

  it("renders crumb labels as plain text, never as markup", () => {
    render(<AppHeader crumbs={[{ label: "<b>bold</b>" }]} />);
    expect(screen.getByText("<b>bold</b>")).toBeInTheDocument();
  });
});
