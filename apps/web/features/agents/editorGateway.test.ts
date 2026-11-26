import { afterEach, describe, expect, it, vi } from "vitest";
import { createAgentGateway } from "./editorGateway";

const ORG = "11111111-1111-1111-1111-111111111111";

function respond(routes: Record<string, unknown>) {
  const calls: { method: string; path: string; body: unknown }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init?: RequestInit) => {
      const path = url.replace("/api/backend", "");
      const method = init?.method ?? "GET";
      calls.push({
        method,
        path,
        body: typeof init?.body === "string" ? (JSON.parse(init.body) as unknown) : null,
      });
      const body = routes[`${method} ${path}`];
      return Promise.resolve(
        new Response(JSON.stringify(body ?? {}), {
          status: body === undefined ? 404 : 200,
          headers: { "content-type": "application/json" },
        }),
      );
    }),
  );
  return calls;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the editor's Agent gateway", () => {
  it("reuses the organization's published Summarizer Agent", async () => {
    const calls = respond({
      [`GET /organizations/${ORG}/agents?include_archived=false`]: [
        { id: "a1", name: "Summarizer", latest_version: 2 },
      ],
      [`GET /organizations/${ORG}/agents/a1/versions`]: [{ id: "v2" }, { id: "v1" }],
    });

    const id = await createAgentGateway(ORG).ensureBuiltinAgent("agent:summarizer");

    expect(id).toBe("v2");
    expect(calls.every((c) => c.method === "GET")).toBe(true);
  });

  it("copies the built-in Summarizer into the organization on first use and publishes it", async () => {
    const calls = respond({
      [`GET /organizations/${ORG}/agents?include_archived=false`]: [],
      [`POST /organizations/${ORG}/agents`]: { id: "a9" },
      [`POST /organizations/${ORG}/agents/a9/publish`]: { id: "v-new" },
    });

    const id = await createAgentGateway(ORG).ensureBuiltinAgent("agent:summarizer");

    expect(id).toBe("v-new");
    const created = calls.find((c) => c.method === "POST" && c.path.endsWith("/agents"));
    expect(created?.body).toMatchObject({ name: "Summarizer", allowed_tools: [] });
  });

  it("refuses a built-in Agent it does not know", async () => {
    respond({});
    await expect(createAgentGateway(ORG).ensureBuiltinAgent("agent:nope")).rejects.toThrow();
  });
});
