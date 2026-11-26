/** Text handling for untrusted payloads (ADR-032): size caps and escaping. Output is plain text. */

export const PAYLOAD_LIMIT_BYTES = 64 * 1024;
export const TREE_DEPTH_LIMIT = 6;

const encoder = new TextEncoder();

export const utf8Length = (text: string): number => encoder.encode(text).length;

/** The longest prefix of `text` that fits in `limit` UTF-8 bytes, cut on a character boundary. */
export function truncateUtf8(text: string, limit: number): { text: string; truncated: boolean } {
  if (text.length * 3 <= limit || utf8Length(text) <= limit) return { text, truncated: false };
  let bytes = 0;
  let end = 0;
  for (const char of text) {
    const size = (char.codePointAt(0) ?? 0) < 0x80 ? 1 : encoder.encode(char).length;
    if (bytes + size > limit) break;
    bytes += size;
    end += char.length;
  }
  return { text: text.slice(0, end), truncated: true };
}

/**
 * Control characters (except tab and newline), DEL, C1 controls and the bidirectional formatting
 * characters. Code points, not a regex with literal characters: invisible characters must never
 * appear in this source file.
 */
function isUnsafe(code: number): boolean {
  return (
    (code <= 0x1f && code !== 0x09 && code !== 0x0a) ||
    (code >= 0x7f && code <= 0x9f) ||
    code === 0x200e ||
    code === 0x200f ||
    (code >= 0x202a && code <= 0x202e) ||
    (code >= 0x2066 && code <= 0x2069)
  );
}

/** Show control and bidirectional override characters as visible backslash-u escapes. */
export function escapeText(text: string): string {
  let out = "";
  for (let i = 0; i < text.length; i += 1) {
    const code = text.charCodeAt(i);
    out += isUnsafe(code)
      ? `\\u${code.toString(16).toUpperCase().padStart(4, "0")}`
      : text.charAt(i);
  }
  return out;
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${String(bytes)} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
}

/**
 * Serialise a payload for display as indented JSON, expanding at most `depth` levels: deeper
 * values are shown as compact text on one line.
 */
const json = (x: unknown): string => JSON.stringify(x);

export function stringifyLimited(value: unknown, depth: number = TREE_DEPTH_LIMIT): string {
  const walk = (v: unknown, level: number): string => {
    if (typeof v !== "object" || v === null) return json(v);
    if (level >= depth) return json(v);
    const pad = "  ".repeat(level + 1);
    const close = "  ".repeat(level);
    if (Array.isArray(v)) {
      if (v.length === 0) return "[]";
      return `[\n${v.map((x) => pad + walk(x, level + 1)).join(",\n")}\n${close}]`;
    }
    const entries = Object.entries(v);
    if (entries.length === 0) return "{}";
    const body = entries.map(([k, x]) => `${pad}${JSON.stringify(k)}: ${walk(x, level + 1)}`);
    return `{\n${body.join(",\n")}\n${close}}`;
  };
  return walk(value, 0);
}
