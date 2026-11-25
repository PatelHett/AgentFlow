/** Seam 3 (drift): committed TypeScript types must equal what the committed JSON Schema generates. */
import { readFileSync } from "node:fs";
import { expect, it } from "vitest";
import { renderTypes, TYPES_PATH } from "../scripts/generate-types";

it("generated types are up to date with workflow.schema.json", async () => {
  expect(readFileSync(TYPES_PATH, "utf8"), "stale types: run `pnpm gen:types`").toBe(
    await renderTypes(),
  );
});
