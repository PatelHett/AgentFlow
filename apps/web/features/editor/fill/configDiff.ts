import { configFieldsFor, type NodeType } from "../model/catalog";

export interface FieldChange {
  key: string;
  label: string;
  /** Rendered as pretty-printed JSON (objects and arrays). */
  json: boolean;
  current: string;
  suggested: string;
}

const isStructured = (value: unknown) => typeof value === "object" && value !== null;

function show(value: unknown): string {
  if (value === undefined || value === null || value === "") return "(empty)";
  if (typeof value === "string") return value;
  return JSON.stringify(value, null, 2);
}

/** The fields a suggestion changes, in the settings panel's order; unknown keys come last. */
export function configDiff(
  type: NodeType,
  current: Record<string, unknown>,
  suggested: Record<string, unknown>,
): FieldChange[] {
  const fields = configFieldsFor(type);
  const known = new Set(fields.map((f) => f.key));
  const ordered = [
    ...fields.map((f) => ({ key: f.key, label: f.label })),
    ...Object.keys(suggested)
      .filter((key) => !known.has(key))
      .map((key) => ({ key, label: key })),
  ];
  return ordered
    .filter(({ key }) => key in suggested)
    .filter(({ key }) => JSON.stringify(current[key]) !== JSON.stringify(suggested[key]))
    .map(({ key, label }) => ({
      key,
      label,
      json: isStructured(current[key]) || isStructured(suggested[key]),
      current: show(current[key]),
      suggested: show(suggested[key]),
    }));
}
