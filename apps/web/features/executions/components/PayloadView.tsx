"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";

import {
  escapeText,
  formatBytes,
  PAYLOAD_LIMIT_BYTES,
  stringifyLimited,
  truncateUtf8,
  utf8Length,
} from "../model/payload";

const MARKER = "[REDACTED]";

function leaves(value: unknown, out: unknown[] = []): unknown[] {
  if (Array.isArray(value)) value.forEach((v) => leaves(v, out));
  else if (typeof value === "object" && value !== null)
    Object.values(value).forEach((v) => leaves(v, out));
  else out.push(value);
  return out;
}

const entirelyHidden = (value: unknown): boolean => {
  const all = leaves(value);
  return all.length > 0 && all.every((v) => v === MARKER);
};

/**
 * One payload of a Step, as plain text (ADR-032). It is always a text node inside a <pre>: never
 * markup, never Markdown, never a link. Oversized payloads show the first 64 KiB (UTF-8 bytes) and
 * an explicit action to fetch the full redacted content; a failed fetch keeps the truncated view.
 */
export function PayloadView({
  label,
  value,
  preview = null,
  bytes,
  onLoadFull,
}: {
  label: string;
  value: unknown;
  preview?: string | null;
  bytes: number | null;
  onLoadFull?: () => Promise<unknown>;
}) {
  const [full, setFull] = useState<{ text: string } | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);

  if (value === null && preview === null && full === null) {
    return <p className="text-sm text-muted-foreground">No data recorded</p>;
  }
  if (full === null && value !== null && entirelyHidden(value)) {
    return <p className="text-sm text-muted-foreground">Hidden for security</p>;
  }

  const source = full?.text ?? preview ?? stringifyLimited(value);
  const shown =
    full === null ? truncateUtf8(source, PAYLOAD_LIMIT_BYTES) : { text: source, truncated: false };
  const truncated = full === null && (preview !== null || shown.truncated);
  const total = bytes ?? utf8Length(source);

  const loadFull = async () => {
    setLoading(true);
    setFailed(false);
    try {
      if (onLoadFull === undefined) {
        setFull({ text: source }); // everything is already here: reveal it
      } else {
        setFull({ text: stringifyLimited(await onLoadFull()) });
      }
    } catch {
      setFailed(true);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="space-y-1.5">
      <pre
        aria-label={label}
        tabIndex={0}
        className="max-h-80 overflow-auto whitespace-pre-wrap break-words rounded-md border bg-muted/40 p-2 font-mono text-xs"
      >
        {escapeText(shown.text)}
      </pre>
      {truncated && (
        <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          <span>Truncated, {formatBytes(total)} total.</span>
          <Button
            variant="outline"
            size="sm"
            disabled={loading}
            onClick={() => {
              void loadFull();
            }}
          >
            {failed ? "Retry" : "Show full content"}
          </Button>
        </div>
      )}
      {failed && (
        <p role="alert" className="text-xs text-destructive">
          Could not load the full content
        </p>
      )}
      {source.includes(MARKER) && (
        <p className="text-xs text-muted-foreground">Some values are hidden for security.</p>
      )}
    </div>
  );
}
