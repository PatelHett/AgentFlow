// @vitest-environment node
/** ADR-033: the connect and callback BFF routes for a personal Gmail connection. */
import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const jar = vi.hoisted(() => ({ values: new Map<string, string>() }));
vi.mock("next/headers", () => ({
  cookies: () =>
    Promise.resolve({
      get: (name: string) => {
        const value = jar.values.get(name);
        return value === undefined ? undefined : { name, value };
      },
      set: () => undefined,
    }),
}));

import { GET as callbackGet } from "./callback/route";
import { POST as connectPost } from "./connect/route";

const ORIGIN = "https://flow.acme.test";
const ORG = "11111111-2222-4333-8444-555555555555";
const BINDING = "af_oauth_0123456789abcdef";
const calls: { url: string; init: RequestInit }[] = [];
let upstream: (url: string) => Response;

beforeEach(() => {
  jar.values = new Map([["af_access", "access-1"]]);
  calls.length = 0;
  vi.stubEnv("PUBLIC_ORIGIN", ORIGIN);
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init: RequestInit) => {
      calls.push({ url, init });
      return Promise.resolve(upstream(url));
    }),
  );
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

const ctx = { params: Promise.resolve({ provider: "gmail" }) };

function connect(body: unknown, headers: Record<string, string> = {}) {
  return connectPost(
    new NextRequest(`${ORIGIN}/api/integrations/gmail/connect`, {
      method: "POST",
      headers: { origin: ORIGIN, "sec-fetch-site": "same-origin", ...headers },
      body: JSON.stringify(body),
    }),
    ctx,
  );
}

function callback(query: string, cookie?: string) {
  return callbackGet(
    new NextRequest(`${ORIGIN}/api/integrations/gmail/callback${query}`, {
      headers: cookie ? { cookie } : {},
    }),
    ctx,
  );
}

describe("connect route", () => {
  it("relays the API's browser-binding cookie, re-scoped to this app's callback", async () => {
    upstream = () => {
      const headers = new Headers({ "content-type": "application/json" });
      headers.append(
        "set-cookie",
        `${BINDING}=nonce-123; Max-Age=600; Path=/integrations/gmail/callback; HttpOnly; SameSite=lax`,
      );
      return new Response(JSON.stringify({ authorization_url: "https://accounts.test/auth" }), {
        status: 200,
        headers,
      });
    };

    const response = await connect({ organization_id: ORG });

    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ authorization_url: "https://accounts.test/auth" });
    const cookie = response.headers.get("set-cookie") ?? "";
    expect(cookie).toContain(`${BINDING}=nonce-123`);
    expect(cookie).toContain("Path=/api/integrations/gmail/callback");
    expect(cookie.toLowerCase()).toContain("httponly");
    expect(cookie.toLowerCase()).toContain("samesite=lax");
    expect(calls[0]?.url).toBe(
      `http://localhost:8000/organizations/${ORG}/integrations/gmail/connect`,
    );
    expect(calls[0]?.init.headers).toMatchObject({ authorization: "Bearer access-1" });
  });

  it("passes the API's explanation through when the Google app is not configured", async () => {
    upstream = () =>
      new Response(JSON.stringify({ detail: "the Google app is not configured; ask an Admin" }), {
        status: 503,
        headers: { "content-type": "application/json" },
      });

    const response = await connect({ organization_id: ORG });

    expect(response.status).toBe(503);
    expect(((await response.json()) as { detail: string }).detail).toContain(
      "Google app is not configured",
    );
    expect(response.headers.get("set-cookie")).toBeNull();
  });

  it("refuses cross-site requests, unknown providers and malformed input without calling the API", async () => {
    const crossSite = await connect({ organization_id: ORG }, { "sec-fetch-site": "cross-site" });
    const badOrg = await connect({ organization_id: "../etc" });
    const badReauth = await connect({ organization_id: ORG, reauthorize: "x?y" });
    const other = await connectPost(
      new NextRequest(`${ORIGIN}/api/integrations/slack/connect`, {
        method: "POST",
        headers: { origin: ORIGIN, "sec-fetch-site": "same-origin" },
        body: "{}",
      }),
      { params: Promise.resolve({ provider: "slack" }) },
    );

    expect([crossSite.status, badOrg.status, badReauth.status, other.status]).toEqual([
      403, 422, 422, 404,
    ]);
    expect(calls).toHaveLength(0);
  });
});

describe("callback route", () => {
  it("hands the code and binding cookie to the API and redirects to the connections page", async () => {
    upstream = () => new Response("{}", { status: 200 });

    const response = await callback("?state=s1&code=c1", `${BINDING}=nonce-123; af_access=x`);

    expect(response.status).toBe(303);
    expect(response.headers.get("location")).toBe(`${ORIGIN}/settings/connections?connected=gmail`);
    expect(calls[0]?.url).toBe(
      "http://localhost:8000/integrations/gmail/callback?state=s1&code=c1",
    );
    const sent = calls[0]?.init.headers as Record<string, string>;
    expect(sent["cookie"]).toBe(`${BINDING}=nonce-123`); // only the binding cookie, never the session
    expect(sent["authorization"]).toBeUndefined();
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(response.headers.get("set-cookie") ?? "").toContain(`${BINDING}=;`);
  });

  it.each([
    [400, "?state=s1&code=c1", "invalid_authorization"],
    [402, "?state=s1&code=c1", "plan_limit"],
    [503, "?state=s1&code=c1", "not_configured"],
    [400, "?state=s1&error=access_denied", "access_denied"],
  ])("maps a %i answer to a fixed error code", async (status, query, expected) => {
    upstream = () => new Response(JSON.stringify({ detail: "internal detail" }), { status });

    const response = await callback(query);

    expect(response.headers.get("location")).toBe(
      `${ORIGIN}/settings/connections?error=${expected}`,
    );
  });

  it("never leaks the code or state into the redirect and survives an unreachable API", async () => {
    upstream = () => {
      throw new Error("down");
    };

    const response = await callback("?state=secret-state&code=secret-code");

    const location = response.headers.get("location") ?? "";
    expect(location).toBe(`${ORIGIN}/settings/connections?error=unreachable`);
    expect(location).not.toContain("secret");
  });

  it("redirects with an error and calls nothing when state is missing", async () => {
    const response = await callback("?code=c1");

    expect(response.headers.get("location")).toContain("error=invalid_authorization");
    expect(calls).toHaveLength(0);
  });
});
