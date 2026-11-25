/**
 * Generates src/generated/workflow.ts from schema/workflow.schema.json.
 * Run: `pnpm --filter @agentflow/workflow-schema gen:types`. Drift is checked by tests/drift.test.ts.
 */
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { compile } from "json-schema-to-typescript";

const root = join(import.meta.dirname, "..");
export const SCHEMA_PATH = join(root, "schema", "workflow.schema.json");
export const TYPES_PATH = join(root, "src", "generated", "workflow.ts");

export async function renderTypes(): Promise<string> {
  const schema = JSON.parse(readFileSync(SCHEMA_PATH, "utf8")) as Parameters<typeof compile>[0];
  return compile(schema, "WorkflowGraph", {
    bannerComment:
      "/* GENERATED from schema/workflow.schema.json by scripts/generate-types.ts. Do not edit. */",
    unreachableDefinitions: true,
    additionalProperties: false,
  });
}

if (import.meta.url === `file://${process.argv[1] ?? ""}`) {
  writeFileSync(TYPES_PATH, await renderTypes());
}
