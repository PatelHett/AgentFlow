import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/apiClient";

import { EXECUTION_ID, ORG_ID, rawExecution } from "../model/fixtures";
import { parseExecutionInfo, type ExecutionInfo } from "../model/schemas";
import { RunAgain } from "./RunAgain";

const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));

const NEW_ID = "99999999-9999-4999-8999-999999999999";

const execution = (over: Record<string, unknown> = {}): ExecutionInfo => {
  const parsed = parseExecutionInfo(rawExecution({ status: "SUCCEEDED", ...over }));
  if (!parsed) throw new Error("bad fixture");
  return parsed;
};

function setup(options: { archived?: boolean; fail?: unknown; info?: ExecutionInfo } = {}) {
  const api = {
    rerun: vi.fn(() =>
      options.fail === undefined
        ? Promise.resolve({ id: NEW_ID })
        : Promise.reject(options.fail as Error),
    ),
    isArchived: vi.fn(() => Promise.resolve(options.archived ?? false)),
  };
  render(<RunAgain organizationId={ORG_ID} execution={options.info ?? execution()} api={api} />);
  return api;
}

beforeEach(() => {
  router.push.mockReset();
});

describe("RunAgain", () => {
  it("starts the same version with the same input and opens the new run", async () => {
    const user = userEvent.setup();
    const api = setup();

    await user.click(await screen.findByRole("button", { name: "Run again" }));

    expect(api.rerun).toHaveBeenCalledWith(ORG_ID, EXECUTION_ID);
    await waitFor(() => {
      expect(router.push).toHaveBeenCalledWith(`/executions/${ORG_ID}/${NEW_ID}`);
    });
  });

  it("is disabled with a reason when the workflow was deleted", async () => {
    setup({ archived: true });

    const button = await screen.findByRole("button", { name: "Run again" });
    await waitFor(() => {
      expect(button).toBeDisabled();
    });
    expect(button).toHaveAccessibleDescription(/deleted/);
  });

  it("is not offered for a Playground run, which has no workflow", () => {
    setup({ info: execution({ playground: true, workflow_id: null }) });

    expect(screen.queryByRole("button", { name: "Run again" })).not.toBeInTheDocument();
  });

  it.each([
    [new ApiError(409, "archived"), /cannot run/i],
    [new ApiError(403, "forbidden"), /not allowed/i],
    [new ApiError(429, "slow down"), /too many/i],
    [new Error("network"), /could not be started/i],
  ])("explains a refusal (%s)", async (error, message) => {
    const user = userEvent.setup();
    setup({ fail: error });

    await user.click(await screen.findByRole("button", { name: "Run again" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(router.push).not.toHaveBeenCalled();
  });
});
