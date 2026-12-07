import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

interface SetCall {
  name: string;
  value: string;
  options: Record<string, unknown>;
}

const jar = vi.hoisted(() => ({
  values: new Map<string, string>(),
  sets: [] as SetCall[],
}));

vi.mock("next/headers", () => ({
  cookies: () =>
    Promise.resolve({
      get: (name: string) => {
        const value = jar.values.get(name);
        return value === undefined ? undefined : { name, value };
      },
      set: (name: string, value: string, options: Record<string, unknown>) => {
        jar.sets.push({ name, value, options });
      },
    }),
}));

let route: typeof Route;

import type * as Route from "./route";

const ORIGIN = "http://localhost:3000";
const upstreamCalls: { url: string; init: RequestInit }[] = [];
let upstream: (url: string, init: RequestInit) => Response | Promise<Response>;

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

function call(
  method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE",
  segments: string[],
  {
    search = "",
    headers = {},
    body,
  }: { search?: string; headers?: Record<string, string>; body?: string } = {},
) {
  const request = new NextRequest(
    `${ORIGIN}/api/backend/${segments.map(encodeURIComponent).join("/")}${search}`,
    {
      method,
      headers: { origin: ORIGIN, host: "localhost:3000", ...headers },
      ...(body === undefined ? {} : { body }),
    },
  );
  return route[method](request, { params: Promise.resolve({ path: segments }) });
}

beforeEach(async () => {
  vi.resetModules(); // the refresh guard is module state
  route = await import("./route");
  jar.values = new Map([
    ["af_access", "access-1"],
    ["af_refresh", "refresh-1"],
  ]);
  jar.sets = [];
  upstreamCalls.length = 0;
  vi.stubEnv("PUBLIC_ORIGIN", ORIGIN);
  upstream = () => json({ ok: true });
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init: RequestInit) => {
      upstreamCalls.push({ url, init });
      return Promise.resolve(upstream(url, init));
    }),
  );
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe("backend proxy: which requests reach the API", () => {
  it("forwards accepting an invitation (the invite link's only call)", async () => {
    const response = await call("POST", ["invitations", "accept"], {
      body: JSON.stringify({ token: "t" }),
    });
    expect(response.status).toBe(200);
    expect(upstreamCalls[0]?.url).toMatch(/\/invitations\/accept$/);
  });

  it.each([
    [["organizations", "..", "auth", "me"]],
    [["organizations", ".", "x"]],
    [["organizations", "a/b"]],
    [["organizations", "a\\b"]],
    [["auth", "login"]],
    [["health"]],
    [["invitations"]],
    [["invitations", "abc"]],
  ])("answers 404 without calling the API for %j", async (segments) => {
    const response = await call("GET", segments);
    expect(response.status).toBe(404);
    expect(upstreamCalls).toHaveLength(0);
  });

  it("encodes each segment so ? and # cannot change the upstream URL", async () => {
    await call("GET", ["organizations", "o1", "workflows", "x?admin=1", "y#frag", "100%"]);

    const sent = new URL(upstreamCalls[0]?.url ?? "");
    expect(sent.pathname).toBe("/organizations/o1/workflows/x%3Fadmin%3D1/y%23frag/100%25");
    expect(sent.search).toBe("");
    expect(sent.hash).toBe("");
  });

  it("forwards If-Match so an Agent Draft save keeps its optimistic-concurrency precondition", async () => {
    await call("PATCH", ["organizations", "o1", "agents", "a1", "draft"], {
      headers: { "if-match": "3" },
      body: "{}",
    });

    expect(upstreamCalls[0]?.init.headers).toMatchObject({ "if-match": "3" });
  });

  it("forwards the query string and the bearer token", async () => {
    await call("GET", ["organizations", "o1", "workflows"], { search: "?limit=5&after=7" });

    expect(upstreamCalls[0]?.url).toMatch(/\/organizations\/o1\/workflows\?limit=5&after=7$/);
    expect(upstreamCalls[0]?.init.headers).toMatchObject({ authorization: "Bearer access-1" });
  });

  it("does not proxy an event stream (it would buffer forever): the stream route owns that path", async () => {
    const stream = ["organizations", "o1", "executions", "e1", "stream"];
    expect((await call("GET", stream)).status).toBe(404);
    expect(upstreamCalls).toHaveLength(0);
  });

  it("exports only GET, POST, PUT, PATCH and DELETE", () => {
    expect(Object.keys(route).sort()).toEqual(["DELETE", "GET", "PATCH", "POST", "PUT"]);
  });
});

describe("backend proxy: cross-site writes", () => {
  const write = (headers: Record<string, string>) =>
    call("POST", ["organizations", "o1", "projects"], { body: "{}", headers });

  it("refuses a write with neither Origin nor Sec-Fetch-Site", async () => {
    const response = await call("POST", ["organizations", "o1", "projects"], {
      body: "{}",
      headers: { origin: "" },
    });
    expect(response.status).toBe(403);
    expect(upstreamCalls).toHaveLength(0);
  });

  it("refuses a foreign Origin even when the Host header is spoofed to match it", async () => {
    const response = await write({ origin: "https://evil.example", host: "evil.example" });
    expect(response.status).toBe(403);
    expect(upstreamCalls).toHaveLength(0);
  });

  it("refuses Sec-Fetch-Site: cross-site", async () => {
    const response = await write({ origin: "", "sec-fetch-site": "cross-site" });
    expect(response.status).toBe(403);
  });

  it("accepts the configured public origin", async () => {
    expect((await write({})).status).toBe(200);
  });

  it("accepts a browser Sec-Fetch-Site: same-origin without an Origin header", async () => {
    expect((await write({ origin: "", "sec-fetch-site": "same-origin" })).status).toBe(200);
  });

  it("does not require either header for reads", async () => {
    const response = await call("GET", ["auth", "me"], { headers: { origin: "" } });
    expect(response.status).toBe(200);
  });
});

describe("backend proxy: refreshing an expired access token", () => {
  function expiredAccessToken() {
    let refreshes = 0;
    upstream = (url, init) => {
      if (url.endsWith("/auth/refresh")) {
        refreshes += 1;
        // Rotating refresh tokens: a token can be used once.
        const used = JSON.parse(init.body as string) as { refresh_token: string };
        return used.refresh_token === "refresh-1" && refreshes === 1
          ? new Promise<Response>((resolve) => {
              setTimeout(() => {
                resolve(
                  json({ access_token: "access-2", refresh_token: "refresh-2", expires_in: 900 }),
                );
              }, 20);
            })
          : json({ detail: "revoked" }, 401);
      }
      const authorization = (init.headers as Record<string, string>)["authorization"];
      return authorization === "Bearer access-2" ? json({ ok: true }) : json({}, 401);
    };
    return () => refreshes;
  }

  it("refreshes once when parallel requests all get 401, and every request succeeds", async () => {
    const refreshes = expiredAccessToken();

    const responses = await Promise.all(
      ["a", "b", "c", "d"].map((id) => call("GET", ["organizations", id])),
    );

    expect(responses.map((r) => r.status)).toEqual([200, 200, 200, 200]);
    expect(refreshes()).toBe(1);
    expect(jar.sets.some((s) => s.name === "af_refresh" && s.value === "refresh-2")).toBe(true);
  });

  it("serves a late request still carrying the rotated-out refresh token", async () => {
    const refreshes = expiredAccessToken();
    await call("GET", ["organizations", "a"]);

    const late = await call("GET", ["organizations", "b"]);

    expect(late.status).toBe(200);
    expect(refreshes()).toBe(1);
  });

  it("clears both cookies when the refresh is rejected", async () => {
    upstream = (url) =>
      url.endsWith("/auth/refresh") ? json({ detail: "revoked" }, 401) : json({}, 401);

    const response = await call("GET", ["organizations", "a"]);

    expect(response.status).toBe(401);
    const cleared = jar.sets.filter((s) => s.options["maxAge"] === 0).map((s) => s.name);
    expect(cleared.sort()).toEqual(["af_access", "af_refresh"]);
  });

  it("keeps the session when the API is unreachable during the refresh", async () => {
    upstream = (url) => {
      if (url.endsWith("/auth/refresh")) throw new Error("connect ECONNREFUSED");
      return json({}, 401);
    };

    const response = await call("GET", ["organizations", "a"]);

    expect(response.status).toBe(502);
    expect(jar.sets).toEqual([]);
  });
});
