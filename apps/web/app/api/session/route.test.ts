import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

interface SetCall {
  name: string;
  value: string;
  options: Record<string, unknown>;
}

const jar = vi.hoisted(() => ({ sets: [] as SetCall[] }));

vi.mock("next/headers", () => ({
  cookies: () =>
    Promise.resolve({
      get: () => undefined,
      set: (name: string, value: string, options: Record<string, unknown>) => {
        jar.sets.push({ name, value, options });
      },
    }),
}));

import type * as Route from "./route";

const ORIGIN = "http://localhost:3000";
let route: typeof Route;

const login = (headers: Record<string, string> = { origin: ORIGIN }) =>
  route.POST(
    new Request(`${ORIGIN}/api/session`, {
      method: "POST",
      headers: { "content-type": "application/json", ...headers },
      body: JSON.stringify({ email: "dev@example.com" }),
    }),
  );

beforeEach(async () => {
  vi.resetModules();
  route = await import("./route");
  jar.sets = [];
  vi.stubEnv("PUBLIC_ORIGIN", ORIGIN);
  vi.stubGlobal(
    "fetch",
    vi.fn(() =>
      Promise.resolve(
        new Response(JSON.stringify({ access_token: "a", refresh_token: "r", expires_in: 900 }), {
          headers: { "content-type": "application/json" },
        }),
      ),
    ),
  );
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe("session cookies", () => {
  it("are httpOnly, SameSite=Strict and scoped to /api", async () => {
    expect((await login()).status).toBe(200);

    expect(jar.sets.map((s) => s.name).sort()).toEqual(["af_access", "af_refresh"]);
    for (const { options } of jar.sets) {
      expect(options).toMatchObject({ httpOnly: true, sameSite: "strict", path: "/api" });
    }
  });

  it("are Secure in production builds", async () => {
    vi.stubEnv("NODE_ENV", "production");
    await login();
    expect(jar.sets.every((s) => s.options["secure"] === true)).toBe(true);
  });

  it("are not Secure outside production, so http://localhost development works", async () => {
    vi.stubEnv("NODE_ENV", "development");
    await login();
    expect(jar.sets.every((s) => s.options["secure"] === false)).toBe(true);
  });

  it("are cleared with an immediate expiry on logout", async () => {
    const response = await route.DELETE(
      new Request(`${ORIGIN}/api/session`, { method: "DELETE", headers: { origin: ORIGIN } }),
    );
    expect(response.status).toBe(200);
    expect(jar.sets.map((s) => [s.name, s.value, s.options["maxAge"]])).toEqual([
      ["af_access", "", 0],
      ["af_refresh", "", 0],
    ]);
  });
});

describe("session routes reject cross-site requests", () => {
  it("refuses a login with no Origin and no Sec-Fetch-Site", async () => {
    expect((await login({})).status).toBe(403);
    expect(jar.sets).toEqual([]);
  });

  it("refuses a login from a foreign Origin", async () => {
    expect((await login({ origin: "https://evil.example" })).status).toBe(403);
  });
});
