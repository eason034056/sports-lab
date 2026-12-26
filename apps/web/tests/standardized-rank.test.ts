import { describe, expect, it } from "vitest";

import { rankByStandardizedEdge } from "../src/lib/derive";

type Row = { prop_id: string; prediction: number; line: number | null; std_10?: number | null };

function order(rows: readonly Row[]): string[] {
  return rankByStandardizedEdge(rows).map((row) => row.prop_id);
}

describe("standardized edge ranking", () => {
  it("compares markets by edge over spread, not by raw edge", () => {
    expect(
      order([
        { prop_id: "points", prediction: 28, line: 25, std_10: 6 },
        { prop_id: "blocks", prediction: 2.5, line: 1.5, std_10: 1 },
      ]),
    ).toEqual(["blocks", "points"]);
  });

  it("treats an under the same as an over of the same size", () => {
    expect(
      order([
        { prop_id: "over", prediction: 12, line: 10, std_10: 4 },
        { prop_id: "under", prediction: 7, line: 10, std_10: 4 },
      ]),
    ).toEqual(["under", "over"]);
  });

  it.each([
    ["missing", undefined],
    ["null", null],
    ["zero", 0],
  ])("puts a row with a %s spread after every row that has one", (_name, std_10) => {
    expect(
      order([
        { prop_id: "no-spread", prediction: 40, line: 10, std_10 },
        { prop_id: "spread", prediction: 10.1, line: 10, std_10: 9 },
      ]),
    ).toEqual(["spread", "no-spread"]);
  });

  it("falls back to the absolute edge when no row has a spread", () => {
    expect(
      order([
        { prop_id: "small", prediction: 11, line: 10 },
        { prop_id: "big", prediction: 6, line: 10 },
      ]),
    ).toEqual(["big", "small"]);
  });

  it("keeps rows without a line last even when they have a spread", () => {
    expect(
      order([
        { prop_id: "unposted", prediction: 30, line: null, std_10: 2 },
        { prop_id: "no-spread", prediction: 11, line: 10 },
        { prop_id: "spread", prediction: 11, line: 10, std_10: 5 },
      ]),
    ).toEqual(["spread", "no-spread", "unposted"]);
  });

  it("breaks a tie by the larger edge, then by id", () => {
    expect(
      order([
        { prop_id: "b", prediction: 11, line: 10, std_10: 2 },
        { prop_id: "a", prediction: 11, line: 10, std_10: 2 },
        { prop_id: "z", prediction: 14, line: 10, std_10: 8 },
      ]),
    ).toEqual(["z", "a", "b"]);
  });

  it("does not reorder the input", () => {
    const rows = [
      { prop_id: "low", prediction: 11, line: 10, std_10: 5 },
      { prop_id: "high", prediction: 15, line: 10, std_10: 5 },
    ];
    rankByStandardizedEdge(rows);
    expect(rows.map((row) => row.prop_id)).toEqual(["low", "high"]);
  });
});
