"use client";

import { ArrowDown, ArrowUp, Download } from "lucide-react";
import { useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/ui/table";
import { cn } from "@/lib/utils";

import { downloadCsv, toCsv } from "../model/csv";

import { NoData } from "./charts";

export interface Column<T> {
  key: string;
  header: string;
  /** The raw value: what sorting and the CSV use. */
  value: (row: T) => string | number | boolean | null;
  /** What the cell shows (default: the value as text). */
  render?: (row: T) => ReactNode;
  numeric?: boolean;
  sortable?: boolean;
}

function compare(a: string | number | boolean | null, b: string | number | boolean | null) {
  if (a === b) return 0;
  if (a === null) return 1; // empty values last whatever the direction
  if (b === null) return -1;
  if (typeof a === "number" && typeof b === "number") return a - b;
  return String(a).localeCompare(String(b));
}

/** A titled table with sortable columns and a client-side CSV download of its rows. */
export function DataTable<T>({
  title,
  filename,
  columns,
  rows,
  rowKey,
  initialSort,
  description,
}: {
  title: string;
  filename: string;
  columns: Column<T>[];
  rows: readonly T[];
  rowKey: (row: T) => string;
  initialSort?: { key: string; direction: "asc" | "desc" };
  description?: ReactNode;
}) {
  const [sort, setSort] = useState(initialSort ?? null);
  const column = sort ? columns.find((c) => c.key === sort.key) : undefined;
  const sorted =
    sort && column
      ? [...rows].sort((a, b) => {
          const order = compare(column.value(a), column.value(b));
          const nulls = column.value(a) === null || column.value(b) === null;
          return sort.direction === "asc" || nulls ? order : -order;
        })
      : rows;
  const titleId = `table-${filename}`;

  return (
    <section aria-labelledby={titleId} className="space-y-2">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h3 id={titleId} className="text-sm font-semibold">
            {title}
          </h3>
          {description && <p className="text-xs text-muted-foreground">{description}</p>}
        </div>
        {rows.length > 0 && (
          <Button
            variant="outline"
            size="sm"
            aria-label={`Download ${title} as CSV`}
            onClick={() => {
              downloadCsv(
                `${filename}.csv`,
                toCsv(
                  columns.map((c) => ({ header: c.header, value: c.value })),
                  sorted,
                ),
              );
            }}
          >
            <Download aria-hidden="true" />
            CSV
          </Button>
        )}
      </div>
      {rows.length === 0 ? (
        <NoData />
      ) : (
        <Table aria-labelledby={titleId}>
          <THead>
            <tr>
              {columns.map((c) => {
                const active = sort?.key === c.key;
                const ariaSort = active
                  ? sort.direction === "asc"
                    ? "ascending"
                    : "descending"
                  : undefined;
                return (
                  <Th key={c.key} aria-sort={ariaSort} className={cn(c.numeric && "text-right")}>
                    {c.sortable === false ? (
                      c.header
                    ) : (
                      <button
                        type="button"
                        onClick={() => {
                          setSort({
                            key: c.key,
                            direction:
                              active && sort.direction === "desc"
                                ? "asc"
                                : active
                                  ? "desc"
                                  : c.numeric
                                    ? "desc"
                                    : "asc",
                          });
                        }}
                        className="inline-flex items-center gap-1 uppercase hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                      >
                        {c.header}
                        {active &&
                          (sort.direction === "asc" ? (
                            <ArrowUp aria-hidden="true" className="size-3" />
                          ) : (
                            <ArrowDown aria-hidden="true" className="size-3" />
                          ))}
                      </button>
                    )}
                  </Th>
                );
              })}
            </tr>
          </THead>
          <TBody>
            {sorted.map((row) => (
              <Tr key={rowKey(row)}>
                {columns.map((c) => (
                  <Td
                    key={c.key}
                    className={cn(c.numeric && "whitespace-nowrap text-right tabular-nums")}
                  >
                    {c.render ? c.render(row) : String(c.value(row) ?? "–")}
                  </Td>
                ))}
              </Tr>
            ))}
          </TBody>
        </Table>
      )}
    </section>
  );
}
