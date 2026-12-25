import { describe, expect, it } from "vitest";

import { boardStatus } from "../src/lib/board-status";
import type { Prop, Slate, SnapshotPoint } from "../src/lib/schema";
import { syntheticSlate } from "../src/lib/synthetic-fixtures";

type Tonight = Record<string, { tip: string; posted: readonly SnapshotPoint[] }>;

function slateWith(tonight: Tonight, extra: Partial<Slate> = {}): Slate {
  const sample = syntheticSlate();
  const [game] = sample.games;
  const [prop] = sample.props;
  if (!game || !prop) {
    throw new Error("the sample board is empty");
  }
  const props = Object.entries(tonight).flatMap(([gameId, { posted }]) =>
    posted.map((point): Prop => ({ ...prop, game_id: gameId, snapshot_point: point, prop_id: `${gameId}-${point}` })),
  );
  return {
    ...sample,
    date_et: "2026-11-10",
    games: Object.entries(tonight).map(([gameId, { tip }]) => ({ ...game, game_id: gameId, tip_et: tip })),
    props,
    ...extra,
  };
}

function eastern(time: string, day = "2026-11-10"): Date {
  return new Date(`${day}T${time}:00-05:00`);
}

const POSTED_TO_6H = ["12h", "6h"] as const;

describe("boardStatus", () => {
  it("is current while every due snapshot is posted", () => {
    const slate = slateWith({ early: { tip: "7:00 PM", posted: POSTED_TO_6H } });
    expect(boardStatus(slate, eastern("15:59"))).toBe("current");
  });

  it("waits 30 minutes before calling a missing snapshot delayed", () => {
    const slate = slateWith({ early: { tip: "7:00 PM", posted: POSTED_TO_6H } });
    expect(boardStatus(slate, eastern("16:29"))).toBe("current");
    expect(boardStatus(slate, eastern("16:30"))).toBe("delayed");
  });

  it.each([
    ["12h", "07:29", "07:30", []],
    ["6h", "13:29", "13:30", ["12h"]],
    ["3h", "16:29", "16:30", ["12h", "6h"]],
    ["1h", "18:29", "18:30", ["12h", "6h", "3h"]],
  ] as const)("expects the %s snapshot of a 7 PM game by then", (_point, before, after, posted) => {
    const slate = slateWith({ early: { tip: "7:00 PM", posted } });
    expect(boardStatus(slate, eastern(before))).toBe("current");
    expect(boardStatus(slate, eastern(after))).toBe("delayed");
  });

  it("stops waiting for a game that has tipped off", () => {
    const slate = slateWith({ early: { tip: "7:00 PM", posted: POSTED_TO_6H } });
    expect(boardStatus(slate, eastern("18:59"))).toBe("delayed");
    expect(boardStatus(slate, eastern("19:00"))).toBe("current");
  });

  it("is delayed when any game is behind, and only for that game", () => {
    const slate = slateWith({
      onTime: { tip: "7:00 PM", posted: ["12h", "6h", "3h"] },
      behind: { tip: "7:30 PM", posted: POSTED_TO_6H },
    });
    const now = eastern("17:15");
    const [onTime, behind] = slate.games;
    expect(boardStatus(slate, now)).toBe("delayed");
    expect(boardStatus(slate, now, onTime ? [onTime] : [])).toBe("current");
    expect(boardStatus(slate, now, behind ? [behind] : [])).toBe("delayed");
  });

  it("does not mind an earlier snapshot that a later one replaced", () => {
    const slate = slateWith({ early: { tip: "7:00 PM", posted: ["12h", "3h"] } });
    expect(boardStatus(slate, eastern("17:00"))).toBe("current");
  });

  it("is delayed when a due game has nothing posted", () => {
    const slate = slateWith({ early: { tip: "7:00 PM", posted: [] } });
    expect(boardStatus(slate, eastern("07:29"))).toBe("current");
    expect(boardStatus(slate, eastern("07:30"))).toBe("delayed");
  });

  it("trusts a board that says it is stale", () => {
    const slate = slateWith(
      { early: { tip: "7:00 PM", posted: ["12h", "6h", "3h"] } },
      {
        freshness: {
          kind: "stale",
          reason: "The 1h run missed.",
          requested_point: "1h",
          served_point: "3h",
          served_date_et: "2026-11-10",
        },
      },
    );
    expect(boardStatus(slate, eastern("16:30"))).toBe("delayed");
  });

  it("keeps last night's board current until 4 AM, then calls it past", () => {
    const slate = slateWith({ late: { tip: "10:00 PM", posted: ["12h", "6h", "3h", "1h"] } });
    expect(boardStatus(slate, eastern("03:59", "2026-11-11"))).toBe("current");
    expect(boardStatus(slate, eastern("04:00", "2026-11-11"))).toBe("past");
    expect(boardStatus(slate, eastern("12:00", "2026-11-20"))).toBe("past");
  });

  it("reads the clock in New York during daylight time too", () => {
    const slate = slateWith({ early: { tip: "7:00 PM", posted: POSTED_TO_6H } }, { date_et: "2027-04-06" });
    expect(boardStatus(slate, new Date("2027-04-06T20:29:00Z"))).toBe("current");
    expect(boardStatus(slate, new Date("2027-04-06T20:30:00Z"))).toBe("delayed");
  });

  it("handles noon and midnight tips", () => {
    const noon = slateWith({ early: { tip: "12:30 PM", posted: ["12h", "6h"] } });
    expect(boardStatus(noon, eastern("09:59"))).toBe("current");
    expect(boardStatus(noon, eastern("10:00"))).toBe("delayed");
  });

  it("does not guess when the tip time cannot be read", () => {
    const slate = slateWith({ early: { tip: "TBD", posted: [] } });
    expect(boardStatus(slate, eastern("18:00"))).toBe("current");
  });
});
