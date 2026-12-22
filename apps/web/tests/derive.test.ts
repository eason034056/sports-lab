import { describe, expect, it } from "vitest";

import { openMarkets } from "../src/lib/board-rules";
import {
  absoluteEdge,
  formatAsOf,
  formatEdge,
  formatSlateKicker,
  lineState,
  rankByAbsoluteEdge,
  resolveSnapshot,
  roundTenth,
} from "../src/lib/derive";
import { syntheticGate } from "../src/lib/synthetic-fixtures";

describe("line and edge", () => {
  it("computes edge as prediction minus the median line", () => {
    expect(lineState({ prediction: 28.5, line: 26.5 })).toEqual({
      kind: "posted",
      line: 26.5,
      edge: 2,
      lean: "over",
    });
    expect(lineState({ prediction: 22, line: 27.5 })).toEqual({
      kind: "posted",
      line: 27.5,
      edge: -5.5,
      lean: "under",
    });
    expect(lineState({ prediction: 10, line: 10 })).toEqual({
      kind: "posted",
      line: 10,
      edge: 0,
      lean: "push",
    });
  });

  it("has no edge or lean when the line is null", () => {
    expect(lineState({ prediction: 3.5, line: null })).toEqual({ kind: "unposted" });
    expect(absoluteEdge({ prediction: 3.5, line: null })).toBeNull();
  });

  it("ranks by absolute edge and leaves unposted props last", () => {
    const rows = [
      { prop_id: "a", prediction: 10, line: 9 },
      { prop_id: "b", prediction: 10, line: 13 },
      { prop_id: "c", prediction: 10, line: null },
      { prop_id: "d", prediction: 13, line: 10 },
    ];
    expect(rankByAbsoluteEdge(rows).map((row) => row.prop_id)).toEqual(["b", "d", "a", "c"]);
    expect(formatEdge(-5.5)).toBe("-5.5");
    expect(formatEdge(4.5)).toBe("+4.5");
    expect(formatEdge(0)).toBe("0.0");
    expect(formatEdge(-0)).toBe("0.0");
  });

  it("rounds half tenths away from zero for both signs", () => {
    expect(roundTenth(0.05)).toBe(0.1);
    expect(roundTenth(-0.05)).toBe(-0.1);
    expect(roundTenth(0.15)).toBe(0.2);
    expect(roundTenth(-0.15)).toBe(-0.2);
    expect(roundTenth(0.25)).toBe(0.3);
    expect(roundTenth(-0.25)).toBe(-0.3);
    expect(roundTenth(0)).toBe(0);
    expect(Object.is(roundTenth(-0), -0)).toBe(false);
    expect(lineState({ prediction: 1.45, line: 1.5 })).toMatchObject({ edge: -0.1, lean: "under" });
    expect(lineState({ prediction: 1.5, line: 1.45 })).toMatchObject({ edge: 0.1, lean: "over" });
    expect(formatEdge(-0.25)).toBe("-0.3");
    expect(formatEdge(0.25)).toBe("+0.3");
  });
});

describe("snapshot fallback", () => {
  it("keeps the requested point when that run posted", () => {
    const resolved = resolveSnapshot(
      [
        { snapshot_point: "3h" as const, prop_id: "posted" },
        { snapshot_point: "6h" as const, prop_id: "older" },
      ],
      "3h",
    );
    expect(resolved).toEqual({
      kind: "exact",
      point: "3h",
      props: [{ snapshot_point: "3h", prop_id: "posted" }],
    });
  });

  it("falls back to the next earlier posted point when a run missed", () => {
    const resolved = resolveSnapshot(
      [{ snapshot_point: "3h" as const, prop_id: "earlier" }],
      "1h",
    );
    expect(resolved.kind).toBe("fallback");
    if (resolved.kind !== "fallback") {
      throw new Error("expected fallback");
    }
    expect(resolved.requested).toBe("1h");
    expect(resolved.served).toBe("3h");
    expect(resolved.props.map((prop) => prop.prop_id)).toEqual(["earlier"]);
  });
});

describe("copy helpers", () => {
  it("formats the prediction timestamp in Eastern Time", () => {
    expect(formatAsOf("2026-11-10T14:42:00.000Z")).toBe("as of Nov 10, 9:42 AM ET");
  });

  it("formats the slate kicker", () => {
    expect(formatSlateKicker("2026-11-10", 6)).toBe("TUE · NOV 10 · 6 GAMES");
    expect(formatSlateKicker("2026-11-31", 6)).toBe("DATE · 2026-11-31 · 6 GAMES");
    expect(formatSlateKicker("2026-13-01", 1)).toBe("DATE · 2026-13-01 · 1 GAME");
  });
});

describe("gate visibility", () => {
  it("keeps every market open even when every gate cell failed", () => {
    const gate = syntheticGate();
    const closed = {
      ...gate,
      cells: gate.cells.map((cell) => ({ ...cell, passed: false })),
    };
    expect(openMarkets(closed)).toEqual([
      "pts",
      "reb",
      "ast",
      "fg3m",
      "stl",
      "blk",
      "pra",
      "pr",
      "pa",
      "ra",
    ]);
  });
});
