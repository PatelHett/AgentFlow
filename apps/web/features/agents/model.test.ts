import { describe, expect, it } from "vitest";

import type { ToolDto } from "./agentApi";
import {
  draftProblems,
  looksLikeSecret,
  newSettings,
  notGrantedSelected,
  publishMessage,
  sensitiveSelected,
} from "./model";

const tool = (name: string, sensitive: boolean, enabled = true): ToolDto => ({
  name,
  description: "",
  enabled,
  requires_approval: sensitive,
  sensitive,
  side_effects: sensitive ? "write" : "none",
});

describe("draftProblems", () => {
  it("accepts a new Agent", () => {
    expect(draftProblems(newSettings("Triage"))).toEqual([]);
  });

  it("treats a null Step token budget (what the API sends for unset) as not set", () => {
    const settings = newSettings("Triage");
    const fromApi = { ...settings, limits: { ...settings.limits, max_tokens: null } };

    expect(draftProblems(fromApi as unknown as typeof settings)).toEqual([]);
  });

  it.each([
    ["an empty name", { name: "" }],
    ["a name over 200 characters", { name: "x".repeat(201) }],
    ["an empty prompt", { system_prompt: " " }],
    ["a prompt over 32 KiB", { system_prompt: "x".repeat(32 * 1024 + 1) }],
    ["a temperature over 2", { temperature: 2.5 }],
    ["a description over 2,000 characters", { description: "x".repeat(2001) }],
  ])("flags %s", (_label, changes) => {
    expect(draftProblems({ ...newSettings("a"), ...changes })).not.toEqual([]);
  });

  it.each([
    ["max_tool_calls", 26],
    ["max_retries", 6],
    ["timeout_seconds", 601],
    ["delegation_depth", 3],
  ])("flags a %s above its maximum", (key, value) => {
    const settings = newSettings("a");
    settings.limits = { ...settings.limits, [key]: value };
    expect(draftProblems(settings)).toHaveLength(1);
  });
});

describe("secret detection", () => {
  it.each(["key sk-abcdefghijklmnopqrstuvwx", "password: hunter2hunter2", "AKIAABCDEFGHIJKLMNOP"])(
    "warns on %s",
    (text) => {
      expect(looksLikeSecret(text)).toBe(true);
    },
  );

  it("does not warn on ordinary instructions", () => {
    expect(looksLikeSecret("Summarize the email in two sentences.")).toBe(false);
  });
});

describe("tool selection", () => {
  const catalogue = [tool("text.transform", false), tool("http.request", true, false)];
  const settings = { ...newSettings("a"), allowed_tools: ["text.transform", "http.request"] };

  it("finds the Sensitive Tools by the backend's own flag", () => {
    expect(sensitiveSelected(settings, catalogue)).toEqual(["http.request"]);
  });

  it("finds the Tools the organization has not granted", () => {
    expect(notGrantedSelected(settings, catalogue)).toEqual(["http.request"]);
  });
});

describe("publishMessage", () => {
  it("names the Tool and who can fix it", () => {
    expect(publishMessage("TOOL_NOT_GRANTED", ["http.request"], "x")).toMatch(
      /http\.request.*Admin/,
    );
  });

  it("falls back to the API's own text for an unknown code", () => {
    expect(publishMessage(null, [], "Request failed (500)")).toBe("Request failed (500)");
  });
});
