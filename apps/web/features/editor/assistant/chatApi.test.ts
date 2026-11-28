import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/apiClient";

import {
  HISTORY_ITEM_LIMIT,
  HISTORY_MAX_ITEMS,
  buildHistory,
  describeChatError,
  generateWorkflow,
} from "./chatApi";

describe("buildHistory", () => {
  it("keeps the newest 20 turns, oldest first", () => {
    const turns = Array.from({ length: 25 }, (_, i) => ({
      role: i % 2 === 0 ? ("user" as const) : ("assistant" as const),
      content: `turn ${String(i)}`,
    }));

    const history = buildHistory(turns);

    expect(history).toHaveLength(HISTORY_MAX_ITEMS);
    expect(history[0]?.content).toBe("turn 5");
    expect(history.at(-1)?.content).toBe("turn 24");
  });

  it("trims each turn to 4000 characters", () => {
    const history = buildHistory([{ role: "user", content: "x".repeat(5000) }]);

    expect(history[0]?.content).toHaveLength(HISTORY_ITEM_LIMIT);
  });
});

describe("generateWorkflow", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("posts description, history and current graph through the BFF proxy", async () => {
    const fetchMock = vi.fn(() =>
      Promise.resolve(
        new Response(JSON.stringify({ graph: {}, reply: "ok" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    await generateWorkflow("org1", {
      description: "add an approval",
      history: [{ role: "user", content: "read mail" }],
      current_graph: null,
    });

    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/backend/organizations/org1/workflows/generate");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({
      description: "add an approval",
      history: [{ role: "user", content: "read mail" }],
      current_graph: null,
    });
  });
});

describe("describeChatError", () => {
  it("points to the LLM provider settings when no provider is configured", () => {
    const described = describeChatError(new ApiError(503, "x"));

    expect(described.message).toMatch(/add an llm provider in settings: llm providers/i);
    expect(described.link).toEqual({
      href: "/settings/llm-providers",
      label: "Open LLM providers",
    });
  });

  it("explains viewers cannot use the assistant", () => {
    expect(describeChatError(new ApiError(403, "x")).message).toMatch(/viewer/i);
  });

  it("explains rate limiting", () => {
    expect(describeChatError(new ApiError(429, "x")).message).toMatch(/too many requests/i);
  });

  it("asks to try again otherwise", () => {
    expect(describeChatError(new Error("boom")).message).toMatch(/try again/i);
    expect(describeChatError(new ApiError(500, "x")).link).toBeUndefined();
  });
});
