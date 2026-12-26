import { describe, expect, it } from "vitest";

import { propsOnBoard, readWhenSaved, slipChanges } from "../src/lib/slip-changes";
import type { Prop } from "../src/lib/schema";
import type { SlipItem } from "../src/lib/slip-types";
import { syntheticSlate } from "../src/lib/synthetic-fixtures";
import { slateWith } from "./slate";

/** Saved when the projection was 29 and the line 26.5. */
const OVER: SlipItem = { propId: "g-1-pts", label: "Drew Lane points", lean: "Over", line: 26.5, prediction: 29, edge: 2.5 };

function now(prop: Partial<Prop>): Prop | undefined {
  return slateWith({ prop_id: "g-1-pts-1h", prediction: 29, line: 26.5, ...prop }).props[0];
}

describe("finding a saved pick on tonight's board", () => {
  it("looks only at each game's newest snapshot", () => {
    const board = propsOnBoard(syntheticSlate());
    expect(board.get("casey-north-pts")?.snapshot_point).toBe("3h");
    expect(board.get("jordan-hale-pts")?.snapshot_point).toBe("1h");
    expect(board.has("casey-north-pts-3h")).toBe(false);
  });

  it("does not find a player who was dropped from the newest snapshot", () => {
    expect(propsOnBoard(syntheticSlate()).has("morgan-peak-reb")).toBe(false);
  });
});

describe("what changed since a pick was saved", () => {
  it("is nothing when the line and the read are the same", () => {
    expect(slipChanges(OVER, now({}))).toEqual([]);
    expect(slipChanges(OVER, now({ prediction: 26.8 }))).toEqual([]);
  });

  it("is a new line", () => {
    expect(slipChanges(OVER, now({ line: 27.5 }))).toEqual([{ kind: "line-moved", line: 27.5 }]);
  });

  it("is a read on the other side", () => {
    expect(slipChanges(OVER, now({ prediction: 25 }))).toEqual([{ kind: "read-flipped", side: "under" }]);
  });

  it("is both when a new line turns the read around", () => {
    expect(slipChanges(OVER, now({ line: 30.5 }))).toEqual([
      { kind: "line-moved", line: 30.5 },
      { kind: "read-flipped", side: "under" },
    ]);
  });

  it("is a read that is gone when the projection lands on the line", () => {
    expect(slipChanges(OVER, now({ prediction: 26.5 }))).toEqual([{ kind: "read-gone" }]);
  });

  it("is a line that was taken down", () => {
    expect(slipChanges(OVER, now({ line: null }))).toEqual([{ kind: "line-removed" }]);
  });

  it("is a prop that is not on the board", () => {
    expect(slipChanges(OVER, undefined)).toEqual([{ kind: "off-board" }]);
  });

  it("compares the read with the read, not with the side the visitor chose", () => {
    const against: SlipItem = { ...OVER, lean: "Under" };
    expect(slipChanges(against, now({}))).toEqual([]);
    expect(slipChanges(against, now({ prediction: 25 }))).toEqual([{ kind: "read-flipped", side: "under" }]);
  });

  it("claims nothing about a pick saved without a line or an edge", () => {
    expect(slipChanges({ propId: "g-1-pts", label: "Drew Lane points" }, now({ prediction: 20 }))).toEqual([]);
  });
});

describe("the read a pick was saved with", () => {
  it("comes from the sign of the edge", () => {
    expect(readWhenSaved(OVER)).toBe("over");
    expect(readWhenSaved({ ...OVER, edge: -2.5 })).toBe("under");
    expect(readWhenSaved({ ...OVER, edge: 0 })).toBeNull();
    expect(readWhenSaved({ propId: "a", label: "b" })).toBeNull();
  });
});
