import { describe, expect, it } from "vitest";

import { toCsv } from "./csv";

describe("toCsv", () => {
  it("writes a header and one line per row, quoting what needs it", () => {
    const csv = toCsv(
      [
        { header: "Name", value: (r: { name: string; runs: number }) => r.name },
        { header: "Runs", value: (r: { name: string; runs: number }) => r.runs },
      ],
      [
        { name: "Plain", runs: 2 },
        { name: 'Has "quotes", commas\nand lines', runs: 0 },
      ],
    );
    expect(csv).toBe('Name,Runs\r\nPlain,2\r\n"Has ""quotes"", commas\nand lines",0\r\n');
  });

  it("neutralises text a spreadsheet would run as a formula", () => {
    const csv = toCsv([{ header: "Reason", value: (r: string) => r }], ["=HYPERLINK(1)", "@x"]);
    expect(csv).toBe("Reason\r\n'=HYPERLINK(1)\r\n'@x\r\n");
  });

  it("leaves numbers, empty values and nulls readable", () => {
    const csv = toCsv([{ header: "V", value: (r: number | null) => r }], [-1, null, 0.5]);
    expect(csv).toBe("V\r\n-1\r\n\r\n0.5\r\n");
  });
});
