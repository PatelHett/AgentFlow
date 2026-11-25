import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { HealthStatus } from "./HealthStatus";

describe("HealthStatus", () => {
  it("shows the API service name, version and an operational state when healthy", () => {
    render(<HealthStatus health={{ status: "ok", service: "agentflow-api", version: "0.1.0" }} />);

    expect(screen.getByRole("status")).toHaveTextContent("API operational");
    expect(screen.getByText("agentflow-api v0.1.0")).toBeInTheDocument();
  });

  it("shows an unavailable state when no health data could be loaded", () => {
    render(<HealthStatus health={null} />);

    expect(screen.getByRole("status")).toHaveTextContent("API unreachable");
  });
});
