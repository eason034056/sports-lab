import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

import {
  MARKET_LABELS,
  POSITIONS,
  SNAPSHOT_POINTS,
} from "../src/lib/domain";
import {
  gamePointSchema,
  gamelogSchema,
  gateReportSchema,
  slateSchema,
} from "../src/lib/schema";

const fixtureDir = path.join(import.meta.dirname, "fixtures", "synthetic");

function readFixture(name: string): unknown {
  return JSON.parse(readFileSync(path.join(fixtureDir, name), "utf8")) as unknown;
}

describe("public JSON schemas", () => {
  it("parses the synthetic slate, including a null line", () => {
    const slate = slateSchema.parse(readFixture("slate.json"));
    expect(slate.date_et).toBe("2026-11-10");
    expect(slate.props.map((prop) => prop.line)).toEqual([25.5, null]);
    expect(JSON.stringify(slate)).not.toContain("p_over");
  });

  it("rejects p_over and opponent rank on a prop", () => {
    const raw = readFixture("slate.json") as {
      props: Record<string, unknown>[];
    };
    const withProbability = structuredClone(raw);
    withProbability.props[0] = { ...withProbability.props[0], p_over: 0.62 };
    expect(() => slateSchema.parse(withProbability)).toThrow(/p_over/);

    const withRank = structuredClone(raw);
    withRank.props[0] = { ...withRank.props[0], opponent_rank: 4 };
    expect(() => slateSchema.parse(withRank)).toThrow(/opponent_rank/);
  });

  it("rejects a position outside the BDL set", () => {
    const raw = readFixture("slate.json") as {
      props: Record<string, unknown>[];
    };
    raw.props[0] = { ...raw.props[0], position: "SG" };
    expect(() => slateSchema.parse(raw)).toThrow();
  });

  it("parses a game file whose props include per-book prices", () => {
    const game = gamePointSchema.parse(readFixture("game-point.json"));
    const posted = game.props[0];
    if (!posted) {
      throw new Error("expected a posted prop");
    }
    expect(posted.books).toEqual([
      { bookmaker: "DraftKings", line: 25.5, over_odds: -110, under_odds: -110 },
      { bookmaker: "FanDuel", line: 25.5, over_odds: -105, under_odds: -115 },
    ]);
    const waiting = game.props[1];
    expect(waiting?.line).toBeNull();
    expect(waiting?.books[0]).toEqual({
      bookmaker: "DraftKings",
      line: null,
      over_odds: null,
      under_odds: null,
    });
  });

  it("parses the 40 market by snapshot gate cells", () => {
    const gate = gateReportSchema.parse(readFixture("gate.json"));
    expect(gate.cells).toHaveLength(40);
    const keys = gate.cells.map((cell) => `${cell.market}:${cell.snapshot_point}`);
    expect(new Set(keys).size).toBe(40);
    const closed = gate.cells.find((cell) => cell.market === "pts" && cell.snapshot_point === "1h");
    expect(closed?.passed).toBe(false);
  });

  it("parses a team game log", () => {
    const log = gamelogSchema.parse(readFixture("gamelog.json"));
    expect(log.team).toBe("NYK");
    expect(log.players[0]?.games[0]?.stats.pra).toBe(42);
  });
});

describe("domain lists", () => {
  it("uses the ten v2 market labels", () => {
    expect(Object.values(MARKET_LABELS)).toEqual([
      "points",
      "rebounds",
      "assists",
      "threes",
      "steals",
      "blocks",
      "PRA",
      "P+R",
      "P+A",
      "R+A",
    ]);
  });

  it("uses BDL positions and the four snapshot points", () => {
    expect(POSITIONS).toEqual(["G", "F", "C", "G-F", "F-C"]);
    expect(SNAPSHOT_POINTS).toEqual(["12h", "6h", "3h", "1h"]);
  });
});
