import { describe, expect, it } from "vitest";

import { latestByGame, latestPoint } from "../src/lib/derive";
import type { SnapshotPoint } from "../src/lib/schema";

function prop(game_id: string, snapshot_point: SnapshotPoint, player: string) {
  return { prop_id: `${game_id}-${player}-${snapshot_point}`, game_id, snapshot_point, player };
}

describe("latest snapshot per game", () => {
  it("lets each game stop at its own newest snapshot", () => {
    const rows = [
      prop("early", "3h", "ann"),
      prop("early", "1h", "ann"),
      prop("late", "6h", "bo"),
      prop("late", "3h", "bo"),
    ];
    expect(latestByGame(rows).map((row) => row.prop_id)).toEqual(["early-ann-1h", "late-bo-3h"]);
  });

  it("does not bring back a player the newest snapshot dropped", () => {
    const rows = [prop("early", "3h", "ann"), prop("early", "3h", "scratched"), prop("early", "1h", "ann")];
    expect(latestByGame(rows).map((row) => row.player)).toEqual(["ann"]);
  });

  it("names the newest point for one game and null for a game with no props", () => {
    const rows = [prop("early", "12h", "ann"), prop("early", "6h", "ann"), prop("late", "12h", "bo")];
    expect(latestPoint(rows, "early")).toBe("6h");
    expect(latestPoint(rows, "late")).toBe("12h");
    expect(latestPoint(rows, "absent")).toBeNull();
    expect(latestByGame([])).toEqual([]);
  });
});
