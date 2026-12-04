import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { getRunDefinition } from "./api";

const ORG = "22222222-2222-4222-8222-222222222222";
const WF = "33333333-3333-4333-8333-333333333333";
const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const graph = {
  schema_version: "1.0",
  nodes: [
    {
      id: "start",
      type: "trigger.manual",
      category: "trigger",
      inputs: [],
      outputs: [],
      metadata: { label: "Start", description: null, position: { x: 0, y: 0 } },
      config: {},
    },
  ],
  edges: [],
};

const versions = [
  { id: "v-id-1", workflow_id: WF, version_number: 1, created_at: "", created_by_id: null },
  { id: "v-id-2", workflow_id: WF, version_number: 2, created_at: "", created_by_id: null },
];

describe("getRunDefinition", () => {
  let fetchMock: ReturnType<typeof vi.fn<(url: string) => Promise<Response>>>;
  beforeEach(() => {
    fetchMock = vi.fn((url: string) => {
      if (url.endsWith("/versions")) return Promise.resolve(json(versions));
      if (url.endsWith("/versions/1")) {
        return Promise.resolve(json({ ...versions[0], definition: graph }));
      }
      return Promise.resolve(json({}, 404));
    });
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("loads the definition of the version the run used, not the latest", async () => {
    const definition = await getRunDefinition(ORG, WF, "v-id-1");
    expect(definition.nodes.map((n) => n.id)).toEqual(["start"]);
    const urls = fetchMock.mock.calls.map((c) => c[0]);
    expect(urls).toContain(`/api/backend/organizations/${ORG}/workflows/${WF}/versions/1`);
    expect(urls.some((u) => u.endsWith("/versions/latest"))).toBe(false);
  });

  it("refuses a version id that the workflow does not have", async () => {
    await expect(getRunDefinition(ORG, WF, "v-id-unknown")).rejects.toThrow();
  });

  it("refuses a stored definition that is not a workflow graph", async () => {
    fetchMock.mockImplementation((url: string) =>
      Promise.resolve(
        url.endsWith("/versions")
          ? json(versions)
          : json({ ...versions[1], definition: { nodes: "nope" } }),
      ),
    );
    await expect(getRunDefinition(ORG, WF, "v-id-2")).rejects.toThrow();
  });
});
