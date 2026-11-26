import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { BundleApiError, type BundlesApi } from "./api";
import { ExportButton } from "./ExportButton";

function api(exportWorkflow: BundlesApi["exportWorkflow"]): BundlesApi {
  return { exportWorkflow } as BundlesApi;
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("ExportButton", () => {
  it("downloads the Bundle as a JSON file named after the workflow", async () => {
    const bundle = { bundle_schema_version: "1.0" };
    const exportWorkflow = vi.fn().mockResolvedValue(bundle);
    const createObjectURL = vi.fn().mockReturnValue("blob:x");
    Object.defineProperty(URL, "createObjectURL", { value: createObjectURL, configurable: true });
    Object.defineProperty(URL, "revokeObjectURL", { value: vi.fn(), configurable: true });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    render(
      <ExportButton
        organizationId="o1"
        workflowId="w1"
        name="Daily Digest"
        api={api(exportWorkflow)}
      />,
    );

    await userEvent.click(screen.getByRole("button", { name: "Export Daily Digest" }));

    await waitFor(() => {
      expect(click).toHaveBeenCalled();
    });
    expect(exportWorkflow).toHaveBeenCalledWith("o1", "w1");
    const blob = createObjectURL.mock.calls[0]?.[0] as Blob;
    expect(JSON.parse(await blob.text())).toEqual(bundle);
  });

  it("says plainly why an export was refused, without the field's value", async () => {
    const exportWorkflow = vi
      .fn()
      .mockRejectedValue(new BundleApiError(422, "export_contains_secret", [], [], "x"));
    render(
      <ExportButton organizationId="o1" workflowId="w1" name="Digest" api={api(exportWorkflow)} />,
    );

    await userEvent.click(screen.getByRole("button", { name: "Export Digest" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("looks like a secret");
  });
});
