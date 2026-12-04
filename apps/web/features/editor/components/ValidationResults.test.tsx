import type { ValidationReport } from "@agentflow/workflow-schema";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { buildNode } from "../model/catalog";
import { ValidationResults } from "./ValidationResults";

const report: ValidationReport = {
  valid: false,
  error_count: 1,
  warning_count: 1,
  issues: [
    {
      code: "MISSING_REQUIRED_FIELD",
      severity: "error",
      node_id: "http_1",
      message: "url is required",
      suggested_resolution: "Enter the URL to call.",
    },
    {
      code: "MISSING_TRIGGER",
      severity: "warning",
      message: "The workflow has no trigger",
      suggested_resolution: "Add a trigger.",
    },
  ],
};

const nodes = [buildNode("action.http", "http_1", { x: 0, y: 0 })];

describe("ValidationResults", () => {
  it("renders nothing before a validation run", () => {
    const { container } = render(<ValidationResults report={null} />);

    expect(container).toBeEmptyDOMElement();
  });

  it("summarises the run and lists each issue with its message and fix", () => {
    render(<ValidationResults report={report} nodes={nodes} />);

    const region = screen.getByRole("region", { name: /validation results/i });
    expect(region).toHaveTextContent(/workflow has errors/i);
    expect(region).toHaveTextContent(/1 error/);
    expect(region).toHaveTextContent(/1 warning/);
    expect(region).toHaveTextContent("url is required");
    expect(region).toHaveTextContent("Enter the URL to call.");
  });

  it("selects the node of an issue when the issue is clicked", async () => {
    const onSelectNode = vi.fn();
    render(<ValidationResults report={report} nodes={nodes} onSelectNode={onSelectNode} />);

    await userEvent
      .setup()
      .click(screen.getByRole("button", { name: /show http request.*url is required/i }));

    expect(onSelectNode).toHaveBeenCalledWith("http_1");
  });

  it("does not make an issue without a node clickable", () => {
    render(<ValidationResults report={report} nodes={nodes} onSelectNode={vi.fn()} />);

    expect(screen.queryByRole("button", { name: /no trigger/i })).not.toBeInTheDocument();
    expect(screen.getByText("The workflow has no trigger")).toBeInTheDocument();
  });

  it("can be dismissed", async () => {
    const onDismiss = vi.fn();
    render(<ValidationResults report={report} onDismiss={onDismiss} />);

    await userEvent
      .setup()
      .click(screen.getByRole("button", { name: /dismiss validation results/i }));

    expect(onDismiss).toHaveBeenCalledOnce();
  });

  it("says so when the workflow is valid", () => {
    render(
      <ValidationResults report={{ valid: true, error_count: 0, warning_count: 0, issues: [] }} />,
    );

    expect(screen.getByRole("region", { name: /validation results/i })).toHaveTextContent(
      /workflow is valid/i,
    );
  });
});
