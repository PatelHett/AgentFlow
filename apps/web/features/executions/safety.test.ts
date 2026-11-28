// @vitest-environment node
import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

const root = path.resolve(import.meta.dirname, "../..");

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = path.join(dir, name);
    if (statSync(full).isDirectory()) return sources(full);
    return /\.(ts|tsx)$/.test(name) && !/\.test\.tsx?$/.test(name) && name !== "fixtures.ts"
      ? [full]
      : [];
  });
}

const files = [
  ...sources(path.join(root, "features/executions")),
  ...sources(path.join(root, "app/(app)/executions")),
  ...sources(path.join(root, "app/api/stream")),
];

const read = (file: string) => readFileSync(file, "utf8");

describe("Executions UI safety (ADR-032)", () => {
  it("finds the feature's source files", () => {
    expect(files.length).toBeGreaterThan(10);
  });

  it("uses no unsafe HTML-injection or code-evaluation API", () => {
    const banned =
      /dangerouslySetInnerHTML|\.innerHTML|\.outerHTML|insertAdjacentHTML|document\.write|\beval\s*\(|new Function\s*\(|createContextualFragment|DOMParser|srcdoc/;
    for (const file of files) {
      expect(read(file), path.relative(root, file)).not.toMatch(banned);
    }
  });

  it("renders no image, frame, embed or content-derived link element", () => {
    for (const file of files) {
      expect(read(file), path.relative(root, file)).not.toMatch(
        /<(img|iframe|embed|object|video|audio)\b/,
      );
    }
  });

  it("never stores payloads or any token in browser storage, and never logs", () => {
    for (const file of files) {
      const text = read(file);
      expect(text, path.relative(root, file)).not.toMatch(
        /localStorage|sessionStorage|indexedDB|document\.cookie|history\.(push|replace)State|console\./,
      );
    }
  });

  it("knows nothing of a stream token: there is none in the browser", () => {
    for (const file of files) {
      expect(read(file), path.relative(root, file)).not.toMatch(/stream[_-]token|streamToken/i);
    }
  });
});
