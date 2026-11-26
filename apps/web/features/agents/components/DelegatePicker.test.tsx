import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { DelegatePicker, type DelegatePickerProps } from "./DelegatePicker";

const options = [
  { versionId: "v-research", agentName: "researcher", version: 2 },
  { versionId: "v-writer", agentName: "writer", version: 1 },
];

function setup(overrides: Partial<DelegatePickerProps> = {}) {
  const props: DelegatePickerProps = {
    options,
    selected: [],
    depth: 1,
    readOnly: false,
    onToggle: vi.fn(),
    ...overrides,
  };
  render(<DelegatePicker {...props} />);
  return props;
}

describe("DelegatePicker", () => {
  it("lists published Agent Versions by their Tool name and pins the version", async () => {
    const props = setup();

    expect(screen.getByLabelText(/agent\.researcher/)).toBeInTheDocument();
    expect(screen.getByText(/version 2/i)).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText(/agent\.writer/));
    expect(props.onToggle).toHaveBeenCalledWith("v-writer");
  });

  it("shows the selection and says a prompt cannot widen what a delegate may use", () => {
    setup({ selected: ["v-research"] });

    expect(screen.getByLabelText(/agent\.researcher/)).toBeChecked();
    expect(screen.getByText(/own Tools and the organization's Grants/i)).toBeInTheDocument();
  });

  it("explains that depth 0 turns delegation off", () => {
    setup({ depth: 0 });

    expect(screen.getByText(/Delegation depth is 0/i)).toBeInTheDocument();
  });

  it("cannot be edited by a viewer", () => {
    setup({ readOnly: true });

    expect(screen.getByLabelText(/agent\.writer/)).toBeDisabled();
  });

  it("stops at ten delegates", () => {
    const many = Array.from({ length: 11 }, (_, n) => ({
      versionId: `v${String(n)}`,
      agentName: `a${String(n)}`,
      version: 1,
    }));
    setup({ options: many, selected: many.slice(0, 10).map((o) => o.versionId) });

    expect(screen.getByLabelText(/agent\.a10/)).toBeDisabled();
  });
});
