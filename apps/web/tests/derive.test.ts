import { describe, expect, it } from "vitest";

import {
  absoluteEdge,
  formatEdge,
  formatGameDay,
  formatSlateKicker,
  lineState,
  rankByStandardizedEdge,
  roundTenth,
} from "../src/lib/derive";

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
    expect(rankByStandardizedEdge(rows).map((row) => row.prop_id)).toEqual(["b", "d", "a", "c"]);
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

describe("copy helpers", () => {
  it("names the day of a game", () => {
    expect(formatGameDay("2026-11-10")).toBe("Tue, Nov 10");
    expect(formatGameDay("2026-11-31")).toBe("2026-11-31");
  });

  it("formats the slate kicker", () => {
    expect(formatSlateKicker("2026-11-10", 6)).toBe("TUE · NOV 10 · 6 GAMES");
    expect(formatSlateKicker("2026-11-31", 6)).toBe("DATE · 2026-11-31 · 6 GAMES");
    expect(formatSlateKicker("2026-13-01", 1)).toBe("DATE · 2026-13-01 · 1 GAME");
  });
});
