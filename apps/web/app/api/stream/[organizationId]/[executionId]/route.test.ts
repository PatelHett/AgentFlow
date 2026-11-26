// @vitest-environment node
import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const jar = vi.hoisted(() => ({ values: new Map<string, string>(), sets: [] as string[] }));
vi.mock("next/headers", () => ({
  cookies: () =>
    Promise.resolve({
      get: (name: string) => {
        const value = jar.values.get(name);
        return value === undefined ? undefined : { name, value };
      },
      set: (name: string) => {
        jar.sets.push(name);
      },
    }),
}));

import type * as Route from "./route";

let route: typeof Route;
const ORG = "22222222-2222-4222-8222-222222222222";
const EXE = "11111111-1111-4111-8111-111111111111";
const ORIGIN = "http://localhost:3000";
const calls: { url: string; init: RequestInit }[] = [];
let upstream: (url: string, init: RequestInit) => Response | Promise<Response>;

function call(
  params: { organizationId: string; executionId: string } = {
    organizationId: ORG,
    executionId: EXE,
  },
  search = "",
  headers: Record<string, string> = {},
) {
  const request = new NextRequest(
    `${ORIGIN}/api/stream/${params.organizationId}/${params.executionId}${search}`,
    { headers: { host: "localhost:3000", "sec-fetch-site": "same-origin", ...headers } },
  );
  return route.GET(request, { params: Promise.resolve(params) });
}

beforeEach(async () => {
  vi.resetModules();
  route = await import("./route");
  jar.values = new Map([
    ["af_access", "access-1"],
    ["af_refresh", "refresh-1"],
  ]);
  jar.sets = [];
  calls.length = 0;
  vi.stubEnv("PUBLIC_ORIGIN", ORIGIN);
  upstream = () => new Response("event: end\ndata: {}\n\n");
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init: RequestInit) => {
      calls.push({ url, init });
      return Promise.resolve(upstream(url, init));
    }),
  );
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe("stream route", () => {
  it("passes events through as they arrive instead of buffering the whole response", async () => {
    let push!: (text: string) => void;
    let close!: () => void;
    const enc = new TextEncoder();
    upstream = () =>
      new Response(
        new ReadableStream({
          start(controller) {
            push = (text) => {
              controller.enqueue(enc.encode(text));
            };
            close = () => {
              controller.close();
            };
          },
        }),
        { headers: { "content-type": "text/event-stream", "x-trace-id": "trace-1" } },
      );

    const response = await call(); // resolves while the upstream is still open
    const reader = (response.body as ReadableStream<Uint8Array>).getReader();
    push("id: 1\nevent: log\ndata: {}\n\n");
    const first = await reader.read();
    close();

    expect(new TextDecoder().decode(first.value)).toContain("id: 1");
    expect(response.headers.get("content-type")).toBe("text/event-stream");
    expect(response.headers.get("cache-control")).toBe("no-cache, no-transform");
    expect(response.headers.get("x-accel-buffering")).toBe("no");
    expect(response.headers.get("x-trace-id")).toBe("trace-1");
  });

  it("authenticates upstream with the bearer header and forwards only the resume position", async () => {
    await call(undefined, "?last_event_id=42&stream_token=evil&x=1");

    const sent = new URL(calls[0]?.url ?? "");
    expect(sent.pathname).toBe(`/organizations/${ORG}/executions/${EXE}/stream`);
    expect([...sent.searchParams.keys()]).toEqual(["last_event_id"]);
    expect(sent.searchParams.get("last_event_id")).toBe("42");
    expect(calls[0]?.init.headers).toMatchObject({
      authorization: "Bearer access-1",
      accept: "text/event-stream",
    });
  });

  it("drops a resume position that is not a plain number", async () => {
    await call(undefined, "?last_event_id=1;drop");
    expect(new URL(calls[0]?.url ?? "").search).toBe("");
  });

  it("answers 404 for ids that are not UUIDs, without calling the API", async () => {
    const response = await call({ organizationId: "x", executionId: EXE });
    expect(response.status).toBe(404);
    expect((await call({ organizationId: ORG, executionId: "../x" })).status).toBe(404);
    expect(calls).toHaveLength(0);
  });

  it("refuses a cross-site request", async () => {
    const response = await call(undefined, "", { "sec-fetch-site": "cross-site" });
    expect(response.status).toBe(403);
    expect(calls).toHaveLength(0);
  });

  it("refreshes an expired access token once and retries", async () => {
    upstream = (url, init) => {
      if (url.endsWith("/auth/refresh")) {
        return new Response(
          JSON.stringify({ access_token: "access-2", refresh_token: "refresh-2", expires_in: 900 }),
          { headers: { "content-type": "application/json" } },
        );
      }
      const auth = (init.headers as Record<string, string>)["authorization"];
      return auth === "Bearer access-2"
        ? new Response("event: end\ndata: {}\n\n")
        : new Response("", { status: 401 });
    };

    const response = await call();

    expect(response.status).toBe(200);
    expect(jar.sets).toContain("af_access");
  });

  it("passes the upstream status through without its body, and answers 502 when it is unreachable", async () => {
    upstream = () => new Response('{"detail":"secret internals"}', { status: 404 });
    const notFound = await call();
    expect(notFound.status).toBe(404);
    expect(await notFound.text()).not.toContain("secret internals");

    upstream = () => Promise.reject(new Error("ECONNREFUSED"));
    expect((await call()).status).toBe(502);
  });

  it("exports only GET", () => {
    expect(Object.keys(route).filter((k) => /^[A-Z]+$/.test(k))).toEqual(["GET"]);
  });
});
