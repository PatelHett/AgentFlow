// @vitest-environment node
/**
 * ADR-018 attack-style tests for the browser-facing BFF (the only place cookies are used):
 * CSRF, cookie flags, request size, path abuse and what is forwarded upstream.
 */
import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

interface Set {
  name: string;
  value: string;
  options: Record<string, unknown>;
}
const jar = {
  store: new Map<string, string>(),
  sets: [] as Set[],
  get(name: string) {
    const value = this.store.get(name);
    return value === undefined ? undefined : { value };
  },
  set(name: string, value: string, options: Record<string, unknown> = {}) {
    this.sets.push({ name, value, options });
  },
};
vi.mock("next/headers", () => ({ cookies: () => Promise.resolve(jar) }));

import { POST as backendPost, GET as backendGet } from "./backend/[...path]/route";
import { DELETE as sessionDelete, POST as sessionPost } from "./session/route";

const HOST = "app.example.test";
const TOKENS = { access_token: "A.B.C", refresh_token: "refresh-1", expires_in: 900 };
let upstream: ReturnType<typeof vi.fn>;

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function request(
  path: string,
  init: { method?: string; headers?: Record<string, string>; body?: string } = {},
): NextRequest {
  return new NextRequest(`https://${HOST}${path}`, {
    method: init.method ?? "POST",
    // Browsers always send Sec-Fetch-Site; the BFF refuses writes that carry neither it nor Origin.
    headers: {
      host: HOST,
      "content-type": "application/json",
      "sec-fetch-site": "same-origin",
      ...init.headers,
    },
    ...(init.body === undefined ? {} : { body: init.body }),
  });
}

const ctx = (...path: string[]) => ({ params: Promise.resolve({ path }) });

beforeEach(() => {
  jar.store.clear();
  jar.sets.length = 0;
  upstream = vi.fn(() => Promise.resolve(json(TOKENS)));
  vi.stubGlobal("fetch", upstream);
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe("CSRF", () => {
  const foreign = [
    { origin: "https://evil.example" },
    { origin: "null" },
    { origin: `https://${HOST}.evil.example` },
    { "sec-fetch-site": "cross-site" },
  ];

  it.each(foreign)("login refuses a cross-site request %j without calling the API", async (h) => {
    const response = await sessionPost(
      request("/api/session", { headers: h, body: JSON.stringify({ email: "a@example.org" }) }),
    );
    expect(response.status).toBe(403);
    expect(upstream).not.toHaveBeenCalled();
    expect(jar.sets).toEqual([]);
  });

  it.each(foreign)("logout refuses a cross-site request %j", async (h) => {
    jar.store.set("af_access", "token");
    const response = await sessionDelete(request("/api/session", { method: "DELETE", headers: h }));
    expect(response.status).toBe(403);
    expect(upstream).not.toHaveBeenCalled();
    expect(jar.sets).toEqual([]);
  });

  it.each(foreign)("the proxy refuses cross-site writes %j", async (h) => {
    jar.store.set("af_access", "token");
    const response = await backendPost(
      request("/api/backend/organizations", { headers: h, body: "{}" }),
      ctx("organizations"),
    );
    expect(response.status).toBe(403);
    expect(upstream).not.toHaveBeenCalled();
  });

  it("accepts the same-origin request", async () => {
    const response = await sessionPost(
      request("/api/session", {
        headers: { origin: `https://${HOST}`, "sec-fetch-site": "same-origin" },
        body: JSON.stringify({ email: "a@example.org" }),
      }),
    );
    expect(response.status).toBe(200);
  });
});

describe("session cookies", () => {
  it("are httpOnly, SameSite=Strict, Secure in production and scoped to /api", async () => {
    vi.stubEnv("NODE_ENV", "production");
    await sessionPost(
      request("/api/session", { body: JSON.stringify({ email: "a@example.org" }) }),
    );
    expect(jar.sets.map((s) => s.name).sort()).toEqual(["af_access", "af_refresh"]);
    for (const { options } of jar.sets) {
      expect(options).toMatchObject({
        httpOnly: true,
        sameSite: "strict",
        secure: true,
        path: "/api",
      });
    }
  });

  it("are never echoed in a response body", async () => {
    const response = await sessionPost(
      request("/api/session", { body: JSON.stringify({ email: "a@example.org" }) }),
    );
    const text = await response.text();
    expect(text).not.toContain(TOKENS.access_token);
    expect(text).not.toContain(TOKENS.refresh_token);
  });
});

describe("login", () => {
  it("sends the password credential to the API when a password is given", async () => {
    await sessionPost(
      request("/api/session", {
        body: JSON.stringify({ email: "Ops@Example.org", password: "pa:ss word" }),
      }),
    );
    const sent = JSON.parse((upstream.mock.calls[0]?.[1] as { body: string }).body) as {
      credential: string;
    };
    expect(sent.credential).toBe("local:Ops@Example.org:pa:ss word");
  });

  it("forwards the client address so the API can rate limit per client", async () => {
    await sessionPost(
      request("/api/session", {
        headers: { "x-forwarded-for": "203.0.113.7" },
        body: JSON.stringify({ email: "a@example.org" }),
      }),
    );
    const headers = (upstream.mock.calls[0]?.[1] as RequestInit).headers as Record<string, string>;
    expect(headers["x-forwarded-for"]).toBe("203.0.113.7");
  });

  it("does not pass a client-supplied chain upstream, only its last hop", async () => {
    await sessionPost(
      request("/api/session", {
        headers: { "x-forwarded-for": "1.1.1.1, 203.0.113.7" },
        body: JSON.stringify({ email: "a@example.org" }),
      }),
    );
    const headers = (upstream.mock.calls[0]?.[1] as RequestInit).headers as Record<string, string>;
    expect(headers["x-forwarded-for"]).toBe("203.0.113.7");
  });

  it("rejects an oversized body with 413 before reading it", async () => {
    const response = await sessionPost(
      request("/api/session", {
        headers: { "content-length": String(10 * 1024 * 1024) },
        body: JSON.stringify({ email: "a@example.org" }),
      }),
    );
    expect(response.status).toBe(413);
    expect(upstream).not.toHaveBeenCalled();
  });
});

describe("rate limiting", () => {
  it("login passes the API's 429 and Retry-After through instead of a generic failure", async () => {
    upstream.mockResolvedValue(
      new Response(JSON.stringify({ detail: "rate limit exceeded" }), {
        status: 429,
        headers: { "content-type": "application/json", "retry-after": "42" },
      }),
    );
    const response = await sessionPost(
      request("/api/session", { body: JSON.stringify({ email: "a@example.org" }) }),
    );
    expect(response.status).toBe(429);
    expect(response.headers.get("retry-after")).toBe("42");
    expect(await response.json()).toEqual({ detail: "rate limit exceeded" });
  });

  it("the proxy returns the API's trace id so a user can quote it in a bug report", async () => {
    jar.store.set("af_access", "cookie-token");
    upstream.mockResolvedValue(
      new Response("{}", {
        status: 200,
        headers: { "content-type": "application/json", "x-trace-id": "ab".repeat(16) },
      }),
    );
    const response = await backendGet(
      request("/api/backend/organizations", { method: "GET" }),
      ctx("organizations"),
    );
    expect(response.headers.get("x-trace-id")).toBe("ab".repeat(16));
  });

  it("the proxy passes 429 and Retry-After through", async () => {
    jar.store.set("af_access", "cookie-token");
    upstream.mockResolvedValue(
      new Response(JSON.stringify({ detail: "rate limit exceeded" }), {
        status: 429,
        headers: { "content-type": "application/json", "retry-after": "7" },
      }),
    );
    const response = await backendGet(
      request("/api/backend/organizations", { method: "GET" }),
      ctx("organizations"),
    );
    expect(response.status).toBe(429);
    expect(response.headers.get("retry-after")).toBe("7");
  });
});

describe("proxy", () => {
  it.each([
    ["auth", "login"],
    ["billing", "webhooks", "mock"],
    ["organizations", "..", "auth", "login"],
    ["health"],
    ["integrations", "gmail", "callback"],
  ])("does not reach %j", async (...path) => {
    const response = await backendGet(
      request(`/api/backend/${path.join("/")}`, { method: "GET" }),
      ctx(...path),
    );
    expect(response.status).toBe(404);
    expect(upstream).not.toHaveBeenCalled();
  });

  it("rejects an oversized write with 413", async () => {
    const response = await backendPost(
      request("/api/backend/organizations", {
        headers: { "content-length": String(10 * 1024 * 1024) },
        body: "{}",
      }),
      ctx("organizations"),
    );
    expect(response.status).toBe(413);
    expect(upstream).not.toHaveBeenCalled();
  });

  it("attaches the cookie token as a bearer header and never returns it", async () => {
    jar.store.set("af_access", "cookie-token");
    upstream.mockResolvedValue(json({ ok: true }));
    const response = await backendGet(
      request("/api/backend/auth/me", { method: "GET" }),
      ctx("auth", "me"),
    );
    const headers = (upstream.mock.calls[0]?.[1] as RequestInit).headers as Record<string, string>;
    expect(headers["authorization"]).toBe("Bearer cookie-token");
    expect(response.headers.get("set-cookie")).toBeNull();
  });
});
