import { describe, expect, it } from "vitest";

import { formatAgreement, readSignals, seasonForSide, type Signal, type SignalInput } from "../src/lib/signals";

function game(date_et: string, minutes: number, pts: number) {
  return {
    date_et,
    opponent: "BOS",
    home: true,
    minutes,
    stats: { pts, reb: 0, ast: 0, fg3m: 0, stl: 0, blk: 0, pr: pts, pa: pts, ra: 0, pra: pts },
  };
}

function season(values: readonly number[]) {
  return values.map((value, index) => game(`2026-11-${String(index + 1).padStart(2, "0")}`, 30, value));
}

const BOOK = { bookmaker: "Book", line: 25.5, over_odds: -110, under_odds: -110 };

function input(changes: Partial<SignalInput> = {}): SignalInput {
  return {
    side: "over",
    prop: { market: "pts", prediction: 28.5, line: 25.5, l10_hits: 5, l10_n: 10, l10_pushes: 0 },
    books: [BOOK],
    season: season([30, 20]),
    ...changes,
  };
}

function pick(signals: readonly Signal[], id: Signal["id"]): Signal {
  const found = signals.find((signal) => signal.id === id);
  if (!found) {
    throw new Error(`missing signal ${id}`);
  }
  return found;
}

function lastTen(side: "over" | "under", l10_hits: number, l10_n: number, l10_pushes = 0): Signal {
  const prop = { market: "pts" as const, prediction: 28.5, line: 25.5, l10_hits, l10_n, l10_pushes };
  return pick(readSignals(input({ side, prop })), "last10");
}

function market(side: "over" | "under", over_odds: number, under_odds: number): Signal {
  return pick(readSignals(input({ side, books: [{ ...BOOK, over_odds, under_odds }] })), "market");
}

function hitRate(side: "over" | "under", overs: number, total: number): Signal {
  const values = Array.from({ length: total }, (_, index) => (index < overs ? 40 : 10));
  return pick(readSignals(input({ side, season: season(values) })), "season");
}

describe("four signal rows", () => {
  it("always returns the same four rows in order", () => {
    const ids = ["market", "last10", "season", "projection"];
    expect(readSignals(input()).map((signal) => signal.id)).toEqual(ids);
    expect(readSignals(input({ books: [], season: [] })).map((signal) => signal.id)).toEqual(ids);
  });

  it("judges the market price by the whole percent it shows", () => {
    expect(market("over", -113, 100)).toMatchObject({ value: "51%", verdict: "neutral" });
    expect(market("over", -115, 100)).toMatchObject({ value: "52%", verdict: "supports" });
    expect(market("under", -113, 100)).toMatchObject({ value: "49%", verdict: "neutral" });
    expect(market("under", -115, 100)).toMatchObject({ value: "48%", verdict: "against" });
  });

  it("says the percent is a market price and names how many books it covers", () => {
    expect(market("under", -110, -110).detail).toBe("No-vig under price, 1 book");
    const two = readSignals(input({ books: [BOOK, BOOK, { ...BOOK, line: 30.5 }] }));
    expect(pick(two, "market").detail).toBe("No-vig over price, 2 books");
  });

  it("judges the last ten by the side being read", () => {
    expect(lastTen("over", 6, 10)).toMatchObject({ value: "6/10", verdict: "supports" });
    expect(lastTen("over", 5, 10)).toMatchObject({ value: "5/10", verdict: "neutral" });
    expect(lastTen("over", 4, 10)).toMatchObject({ value: "4/10", verdict: "against" });
    expect(lastTen("under", 3, 10)).toMatchObject({ value: "7/10", verdict: "supports" });
    expect(lastTen("under", 3, 10, 3)).toMatchObject({ value: "4/10", verdict: "against" });
    expect(lastTen("under", 3, 10).detail).toBe("Under 25.5 in 7 of 10");
  });

  it("uses the same share when fewer than ten games were played", () => {
    expect(lastTen("over", 3, 5)).toMatchObject({ value: "3/5", verdict: "supports" });
    expect(lastTen("over", 4, 7)).toMatchObject({ value: "4/7", verdict: "neutral" });
    expect(lastTen("over", 2, 5)).toMatchObject({ value: "2/5", verdict: "against" });
  });

  it("judges the season hit rate at 55 and 45 percent", () => {
    expect(hitRate("over", 11, 20)).toMatchObject({ value: "55%", verdict: "supports" });
    expect(hitRate("over", 10, 20)).toMatchObject({ value: "50%", verdict: "neutral" });
    expect(hitRate("over", 9, 20)).toMatchObject({ value: "45%", verdict: "against" });
    expect(hitRate("under", 9, 20)).toMatchObject({ value: "55%", verdict: "supports" });
  });

  it("shows the projection without judging it", () => {
    const over = pick(readSignals(input()), "projection");
    expect(over).toMatchObject({ value: "28.5", verdict: "our-read", detail: "+3.0 vs line 25.5" });
    const prop = { market: "pts" as const, prediction: 20, line: 25.5, l10_hits: 5, l10_n: 10, l10_pushes: 0 };
    const under = pick(readSignals(input({ side: "under", prop })), "projection");
    expect(under).toMatchObject({ value: "20.0", verdict: "our-read", detail: "-5.5 vs line 25.5" });
  });

  it("writes a whole-number line the way the boards do", () => {
    const prop = { market: "pts" as const, prediction: 28.5, line: 25, l10_hits: 6, l10_n: 10, l10_pushes: 1 };
    expect(readSignals(input({ prop })).map((signal) => signal.detail)).toEqual([
      "No book prices both sides at 25.0",
      "Over 25.0 in 6 of 10",
      "Season avg 25.0 vs line 25.0",
      "+3.5 vs line 25.0",
    ]);
  });

  it("marks a row with no data as unknown instead of neutral", () => {
    const prop = { market: "pts" as const, prediction: 28.5, line: 25.5, l10_hits: 0, l10_n: 0, l10_pushes: 0 };
    const signals = readSignals(input({ prop, books: [], season: [] }));
    for (const id of ["market", "last10", "season"] as const) {
      expect(pick(signals, id)).toMatchObject({ value: "—", verdict: "unknown", share: null });
    }
  });
});

describe("season record", () => {
  it("leaves out games the player did not play and counts pushes in the total", () => {
    const games = [game("2026-11-01", 30, 30), game("2026-11-02", 0, 0), game("2026-11-03", 28, 25), game("2026-11-04", 28, 20)];
    expect(seasonForSide(games, "pts", 25, "over")).toEqual({ hits: 1, n: 3, average: 25 });
    expect(seasonForSide(games, "pts", 25, "under")).toEqual({ hits: 1, n: 3, average: 25 });
  });

  it("has no record before the first game", () => {
    expect(seasonForSide([game("2026-11-02", 0, 0)], "pts", 25, "over")).toBeNull();
  });
});

describe("agreement line", () => {
  function verdicts(...values: Signal["verdict"][]): Signal[] {
    const ids = ["market", "last10", "season", "projection"] as const;
    return values.map((verdict, index) => ({
      id: ids[index] ?? "projection",
      label: "",
      detail: "",
      value: "",
      share: null,
      verdict,
    }));
  }

  it("never counts the projection", () => {
    expect(formatAgreement(verdicts("supports", "against", "supports", "our-read"))).toBe("2 of 3 other signals agree");
    expect(formatAgreement(verdicts("neutral", "against", "neutral", "our-read"))).toBe("0 of 3 other signals agree");
  });

  it("counts only the rows that have data", () => {
    expect(formatAgreement(verdicts("unknown", "against", "supports", "our-read"))).toBe("1 of 2 other signals agree");
    expect(formatAgreement(verdicts("unknown", "unknown", "supports", "our-read"))).toBe("1 of 1 other signal agrees");
    expect(formatAgreement(verdicts("unknown", "unknown", "unknown", "our-read"))).toBeNull();
  });
});
