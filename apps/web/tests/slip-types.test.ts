import { describe, expect, it } from "vitest";

import { toRead } from "../src/lib/reads";
import { parseSlip, slipItem, stablePropId } from "../src/lib/slip-types";
import { syntheticSlate } from "../src/lib/synthetic-fixtures";
import { slateWith } from "./slate";

function stored(...items: object[]): string {
  return JSON.stringify(items);
}

describe("one identity for a prop all day", () => {
  it.each(["12h", "6h", "3h", "1h"])("ignores the %s snapshot at the end of a published ID", (point) => {
    expect(stablePropId(`18447001-237-pts-${point}`)).toBe("18447001-237-pts");
  });

  it("leaves an ID without a snapshot alone", () => {
    expect(stablePropId("18447001-237-pts")).toBe("18447001-237-pts");
    expect(stablePropId("old-1")).toBe("old-1");
    expect(stablePropId("game-3h-pts")).toBe("game-3h-pts");
  });
});

describe("reading a slip saved by an older version", () => {
  it("drops the snapshot from the ID and keeps everything else", () => {
    const old = {
      propId: "18447001-237-pts-3h",
      label: "Casey North points",
      player: "Casey North",
      market: "points",
      point: "3h",
      line: 26.5,
      lean: "Over",
      prediction: 31,
      edge: 4.5,
      team: "NYK",
      gameId: "18447001",
      matchup: "BOS @ NYK",
    };
    expect(parseSlip(stored(old))).toEqual([{ ...old, propId: "18447001-237-pts" }]);
  });

  it("keeps the last of two picks that turn out to be the same prop", () => {
    const items = parseSlip(
      stored(
        { propId: "g-1-pts-6h", label: "Casey North points", line: 25.5 },
        { propId: "g-2-reb-6h", label: "Riley West rebounds" },
        { propId: "g-1-pts-3h", label: "Casey North points", line: 26.5 },
      ),
    );
    expect(items).toEqual([
      { propId: "g-1-pts", label: "Casey North points", line: 26.5 },
      { propId: "g-2-reb", label: "Riley West rebounds" },
    ]);
  });

  it("keeps a pick whose ID it does not recognize", () => {
    expect(parseSlip(stored({ propId: "old-1", label: "Casey North points" }))).toEqual([
      { propId: "old-1", label: "Casey North points" },
    ]);
  });

  it("reads the first field names", () => {
    const [item] = parseSlip(stored({ propId: "a", label: "Riley West points", snapshot: "1h", game_id: "g", lean: "over" }));
    expect(item).toEqual({ propId: "a", label: "Riley West points", point: "1h", gameId: "g", lean: "Over" });
  });

  it("skips what is not a pick, and any field it cannot read", () => {
    expect(
      parseSlip(stored({ label: "no ID" }, { propId: "a" }, { propId: "b", label: "Kept", line: "26.5", dateEt: "2026-13-45" })),
    ).toEqual([{ propId: "b", label: "Kept" }]);
    expect(parseSlip("[null, 3, \"x\"]")).toEqual([]);
  });

  it.each([null, "", "{", "{}", "7"])("starts empty from %j", (text) => {
    expect(parseSlip(text)).toEqual([]);
  });
});

describe("saving a pick", () => {
  const slate = slateWith({ prop_id: "18447001-237-pts-3h", prediction: 22, line: 27.5 });
  const [prop] = slate.props;
  const read = prop ? toRead(prop) : null;
  const game = syntheticSlate().games.find(({ game_id }) => game_id === "syn-den-min");
  if (!read || !game) {
    throw new Error("expected a read in a sample game");
  }

  it("locks the side, the line, the numbers, and the night", () => {
    expect(slipItem(read, "under", game, "2026-11-10")).toEqual({
      propId: "18447001-237-pts",
      label: "Drew Lane points",
      player: "Drew Lane",
      market: "points",
      point: "3h",
      line: 27.5,
      lean: "Under",
      prediction: 22,
      edge: -5.5,
      team: "MIN",
      gameId: "syn-den-min",
      matchup: "DEN @ MIN",
      dateEt: "2026-11-10",
    });
  });

  it("comes back from storage as it was saved", () => {
    const item = slipItem(read, "over", game, "2026-11-10");
    expect(parseSlip(JSON.stringify([item]))).toEqual([item]);
  });
});
