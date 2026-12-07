import { afterEach, describe, expect, it, vi } from "vitest";

import { listWorkflowNames } from "./api";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("listWorkflowNames", () => {
  it("includes deleted workflows, so their past runs keep a name, and marks them", async () => {
    const fetchMock = vi.fn(() =>
      Promise.resolve(
        new Response(
          JSON.stringify([
            { id: "a", project_id: "p", name: "Live", description: null, archived_at: null },
            {
              id: "b",
              project_id: "p",
              name: "Old",
              description: null,
              archived_at: "2026-12-07T10:00:00Z",
            },
          ]),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    const names = await listWorkflowNames("o1");

    expect(fetchMock).toHaveBeenCalledWith(
      "/api/backend/organizations/o1/workflows?include_archived=true",
      expect.anything(),
    );
    expect(names.get("a")).toBe("Live");
    expect(names.get("b")).toBe("Old (deleted)");
  });
});
