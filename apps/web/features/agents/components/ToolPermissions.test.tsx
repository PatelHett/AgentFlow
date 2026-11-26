import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { ToolDto } from "../agentApi";
import { ToolPermissions, type ToolPermissionsProps } from "./ToolPermissions";

const catalogue: ToolDto[] = [
  {
    name: "text.transform",
    description: "Transform text",
    enabled: true,
    requires_approval: false,
    sensitive: false,
    side_effects: "none",
  },
  {
    name: "http.request",
    description: "Call a URL",
    enabled: false,
    requires_approval: false,
    sensitive: true,
    side_effects: "write",
  },
];

function setup(overrides: Partial<ToolPermissionsProps> = {}) {
  const props: ToolPermissionsProps = {
    catalogue,
    selected: [],
    mode: "approval",
    readOnly: false,
    onToggle: vi.fn(),
    ...overrides,
  };
  render(<ToolPermissions {...props} />);
  return props;
}

describe("ToolPermissions", () => {
  it("shows a sensitivity indicator for every Tool", () => {
    setup();

    expect(screen.getAllByText(/Read-only: runs directly/)).toHaveLength(1);
    expect(screen.getAllByText(/Sensitive: always needs an approval/)).toHaveLength(1);
  });

  it("says which Tools the organization has not granted", () => {
    setup();

    expect(screen.getAllByText("Not granted to this organization")).toHaveLength(1);
  });

  it("toggles a Tool by name", async () => {
    const props = setup();

    await userEvent.setup().click(screen.getByRole("checkbox", { name: "text.transform" }));

    expect(props.onToggle).toHaveBeenCalledWith("text.transform");
  });

  it("warns when a Sensitive Tool is selected in Autonomous mode", () => {
    setup({ selected: ["http.request"], mode: "autonomous" });

    expect(screen.getByRole("alert")).toHaveTextContent(
      /Autonomous mode cannot use a Sensitive Tool/,
    );
  });

  it("does not warn in Approval mode", () => {
    setup({ selected: ["http.request"], mode: "approval" });

    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("is read-only for a Viewer", () => {
    setup({ readOnly: true });

    expect(screen.getByRole("checkbox", { name: "text.transform" })).toBeDisabled();
  });
});
