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
    const size = char.codePointAt(0)! < 0x80 ? 1 : encoder.encode(char).length;
    if (bytes + size > limit) break;
    bytes += size;
    end += char.length;
  }
  return { text: text.slice(0, end), truncated: true };
}

// C0/C1 controls except tab and newline, DEL, and the bidirectional formatting characters.
const UNSAFE = /[\u0000-\u0008\u000B-\u001F\u007F-\u009F‎‏‪-‮⁦-⁩]/g;

/** Show control and bidirectional override characters as visible `\uXXXX` escapes. */
export function escapeText(text: string): string {
  return text.replace(UNSAFE, (c) => `\\u${c.charCodeAt(0).toString(16).toUpperCase().padStart(4, "0")}`);
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${String(bytes)} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
}

/** Serialise a payload for display: stable, indented JSON (strings keep their text). */
export function stringify(value: unknown): string {
  return JSON.stringify(value, null, 2) ?? "null";
}
