import { describe, expect, it } from "vitest";

import { escapeText, formatBytes, truncateUtf8, utf8Length, PAYLOAD_LIMIT_BYTES } from "./payload";

describe("payload text", () => {
  it("measures the cap in UTF-8 bytes of the serialised payload, not characters", () => {
    expect(PAYLOAD_LIMIT_BYTES).toBe(65536);
    expect(utf8Length("é")).toBe(2);
    expect(utf8Length("😀")).toBe(4);
    const text = "é".repeat(40_000); // 40,000 characters, 80,000 bytes
    const cut = truncateUtf8(text, PAYLOAD_LIMIT_BYTES);
    expect(cut.truncated).toBe(true);
    expect(utf8Length(cut.text)).toBeLessThanOrEqual(PAYLOAD_LIMIT_BYTES);
    expect(cut.text.length).toBe(32768);
    expect(truncateUtf8("short", PAYLOAD_LIMIT_BYTES)).toEqual({ text: "short", truncated: false });
  });

  it("never cuts inside a character", () => {
    const cut = truncateUtf8("😀😀😀", 6); // two emoji need 8 bytes; 6 fits one
    expect(cut.text).toBe("😀");
  });

  it("shows control and bidirectional override characters escaped", () => {
    const hostile = ["a", 0x0, "b", 0x1b, "c", 0x202e, "d", 0x2066, "e", 0x200f, "f"]
      .map((p) => (typeof p === "number" ? String.fromCharCode(p) : p))
      .join("");
    expect(escapeText(hostile)).toBe("a\\u0000b\\u001Bc\\u202Ed\\u2066e\\u200Ff");
    expect(escapeText("line1\nline2\ttab")).toBe("line1\nline2\ttab"); // layout whitespace stays
    expect(escapeText("<script>alert(1)</script> **x** https://a.example")).toBe(
      "<script>alert(1)</script> **x** https://a.example",
    );
  });

  it("formats sizes", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(1536)).toBe("1.5 KiB");
    expect(formatBytes(1_258_291)).toBe("1.2 MiB");
  });
});
