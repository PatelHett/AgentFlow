/** Seam 3: the same fixtures are accepted/rejected by the TypeScript validator as by the Python models. */
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { validateWorkflowGraph } from "../src/validate";

const fixtures = join(import.meta.dirname, "..", "fixtures");

function load(kind: string): [string, unknown][] {
  const dir = join(fixtures, kind);
  return readdirSync(dir)
    .filter((name) => name.endsWith(".json"))
    .sort()
    .map((name) => [name, JSON.parse(readFileSync(join(dir, name), "utf8")) as unknown]);
}

describe("valid fixtures", () => {
  it.each(load("valid"))("%s is accepted", (_name, json) => {
    const result = validateWorkflowGraph(json);
    expect(result.ok).toBe(true);
  });

  it.each(load("valid"))("%s round-trips through JSON unchanged", (_name, json) => {
    const result = validateWorkflowGraph(json);
    if (!result.ok) throw new Error(result.errors.join("; "));
    expect(JSON.parse(JSON.stringify(result.graph))).toEqual(json);
  });
});

describe.each(["invalid/structural", "invalid/semantic"])("%s fixtures", (kind) => {
  it.each(load(kind))("%s is rejected", (_name, json) => {
    const result = validateWorkflowGraph(json);
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.errors.length).toBeGreaterThan(0);
  });
});
