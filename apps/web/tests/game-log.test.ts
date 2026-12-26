import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

import {
  activeFilters,
  chartScale,
  chronological,
  DEFAULT_CHOICES,
  filterGameLog,
  formatHitRate,
  lineToStart,
  missedGames,
  moveLine,
  opponentsFaced,
  rankTeammates,
  sideAgainstLine,
  summarizeGames,
  type GamelogPlayer,
  type LoggedGame,
} from "../src/lib/game-log";
import { formatAmericanOdds } from "../src/lib/odds";
import { syntheticGamePoint, syntheticGamelog } from "../src/lib/synthetic-fixtures";

const TEAMS = ["NYK", "BOS", "CLE", "ORL", "LAL", "OKC", "DEN", "MIN", "SAS", "DAL", "GSW", "PHX"] as const;

function row(date: string, value: number, home = true, opponent = "BOS"): LoggedGame {
  return {
    date_et: date,
    opponent,
    home,
    minutes: 30,
    stats: {
      pts: value,
      reb: 1,
      ast: 1,
      fg3m: 1,
      stl: 1,
      blk: 1,
      pr: value + 1,
      pa: value + 1,
      ra: 2,
      pra: value + 2,
    },
  };
}

describe("american odds", () => {
  it("prints the sign on positive prices and leaves negatives signed", () => {
    expect(formatAmericanOdds(-110)).toBe("-110");
    expect(formatAmericanOdds(100)).toBe("+100");
    expect(formatAmericanOdds(0)).toBe("0");
    expect(formatAmericanOdds(null)).toBe("—");
  });
});

describe("hit rate and line side", () => {
  it("formats a plain hits over attempts percentage", () => {
    expect(formatHitRate(7, 10)).toBe("7/10 · 70%");
    expect(formatHitRate(1, 3)).toBe("1/3 · 33%");
    expect(formatHitRate(0, 0)).toBe("0/0");
  });

  it("classifies a stat against the selected line", () => {
    expect(sideAgainstLine(11, 10)).toBe("over");
    expect(sideAgainstLine(9, 10)).toBe("under");
    expect(sideAgainstLine(10, 10)).toBe("push");
  });

  it("summarizes overs, unders, the average, and the delta", () => {
    const games = [row("2026-11-01", 10), row("2026-11-02", 20), row("2026-11-03", 15)];
    expect(summarizeGames(games, "pts", 15)).toEqual({
      count: 3,
      overs: 1,
      unders: 1,
      pushes: 1,
      average: 15,
      delta: 0,
    });
    expect(summarizeGames(games, "pts", null)).toMatchObject({
      overs: 0,
      unders: 0,
      pushes: 0,
      average: 15,
      delta: null,
    });
    expect(summarizeGames([], "pts", 10)).toEqual({
      count: 0,
      overs: 0,
      unders: 0,
      pushes: 0,
      average: null,
      delta: null,
    });
  });
});

describe("synthetic books and game logs", () => {
  it("gives posted props five books and leaves unposted props with none", () => {
    const bos = syntheticGamePoint("syn-bos-nyk", "3h");
    const posted = bos.props.filter((prop) => prop.line !== null);
    const unposted = bos.props.filter((prop) => prop.line === null);
    expect(posted.length).toBeGreaterThan(0);
    expect(unposted.length).toBeGreaterThan(0);
    expect(posted.every((prop) => prop.books.length === 5)).toBe(true);
    expect(unposted.every((prop) => prop.books.length === 0)).toBe(true);
    expect(posted.some((prop) => prop.books.some((book) => book.over_odds !== null && book.over_odds > 0))).toBe(true);

    const waiting = syntheticGamePoint("syn-gsw-phx", "3h");
    expect(waiting.props.length).toBeGreaterThan(0);
    expect(waiting.props.every((prop) => prop.line === null && prop.books.length === 0)).toBe(true);
  });

  it("builds 22 to 25 home and away games for every roster player", () => {
    for (const team of TEAMS) {
      const log = syntheticGamelog("2026-11-10", team);
      expect(log.players.length).toBeGreaterThanOrEqual(3);
      for (const person of log.players) {
        expect(person.games.length).toBeGreaterThanOrEqual(22);
        expect(person.games.length).toBeLessThanOrEqual(25);
        expect(person.games.some((game) => game.home)).toBe(true);
        expect(person.games.some((game) => !game.home)).toBe(true);
      }
    }
  });

  it("keeps fictional names out of the fixture source", () => {
    const source = readFileSync(path.join(import.meta.dirname, "../src/lib/synthetic-fixtures.ts"), "utf8");
    for (const name of ["LeBron", "Curry", "Jokic", "Doncic", "Tatum", "Giannis", "Embiid", "Wembanyama", "Durant"]) {
      expect(source).not.toContain(name);
    }
  });
});

describe("game log filters", () => {
  const log = syntheticGamelog("2026-11-10", "NYK");
  const casey = log.players.find((person) => person.player === "Casey North");
  const eden = log.players.find((person) => person.player === "Eden Brooks");
  const micah = log.players.find((person) => person.player === "Micah Lang");
  if (!casey || !eden || !micah) {
    throw new Error("synthetic NYK roster is missing a player");
  }

  const base = { ...DEFAULT_CHOICES, games: casey.games, roster: log.players };

  it("windows by last n and season", () => {
    const last5 = filterGameLog({ ...base, window: "l5" });
    const last10 = filterGameLog({ ...base, window: "l10" });
    const last20 = filterGameLog({ ...base, window: "l20" });
    const season = filterGameLog({ ...base, window: "season" });
    const newest = [...casey.games].sort((left, right) => right.date_et.localeCompare(left.date_et));
    expect(last5.map((game) => game.date_et)).toEqual(newest.slice(0, 5).map((game) => game.date_et));
    expect(last10).toHaveLength(10);
    expect(last20).toHaveLength(20);
    expect(season).toHaveLength(casey.games.length);
    expect(chronological(last5)[0]?.date_et).toBe(last5[last5.length - 1]?.date_et);
  });

  it("keeps one opponent, inside the window", () => {
    const boston = filterGameLog({ ...base, window: "season", opponent: "BOS" });
    expect(boston.length).toBeGreaterThanOrEqual(2);
    expect(boston.every((game) => game.opponent === "BOS")).toBe(true);
    const recent = filterGameLog({ ...base, window: "l10" }).filter((game) => game.opponent === "BOS");
    expect(filterGameLog({ ...base, window: "l10", opponent: "BOS" })).toEqual(recent);
  });

  it("counts a game without a recorded lineup as neither a start nor a bench game", () => {
    const games = [true, false, null, undefined].map((starter, index) => ({
      ...row(`2026-11-0${index + 1}`, 10),
      ...(starter === undefined ? {} : { starter }),
    }));
    const dates = (role: "all" | "starter" | "bench"): string[] =>
      filterGameLog({ ...base, games, role }).map((game) => game.date_et);
    expect(dates("starter")).toEqual(["2026-11-01"]);
    expect(dates("bench")).toEqual(["2026-11-02"]);
    expect(dates("all")).toHaveLength(4);
  });

  it("applies venue after the window and can match nothing", () => {
    const last5 = filterGameLog({ ...base, window: "l5" });
    const last5Home = filterGameLog({ ...base, window: "l5", venue: "home" });
    expect(last5Home.length).toBeGreaterThan(0);
    expect(last5Home.length).toBeLessThan(last5.length);
    expect(last5Home.every((game) => game.home)).toBe(true);
    expect(last5Home.every((game) => last5.some((item) => item.date_et === game.date_et))).toBe(true);
    expect(
      filterGameLog({
        ...base,
        games: casey.games.filter((game) => game.home),
        window: "season",
        venue: "away",
      }),
    ).toEqual([]);
  });

  it("treats minutes above zero as played and a missing entry as did not play", () => {
    const season = filterGameLog({ ...base, window: "season" });
    const ignored = filterGameLog({
      ...base,
      window: "season",
      teammates: ["Eden Brooks"],
      teammateMode: "any",
    });
    expect(ignored.map((game) => game.date_et)).toEqual(season.map((game) => game.date_et));
    expect(filterGameLog({ ...base, window: "season", teammateMode: "played" })).toHaveLength(season.length);

    const zeroDates = eden.games.filter((game) => game.minutes === 0).map((game) => game.date_et);
    expect(zeroDates.length).toBeGreaterThan(0);
    const out = filterGameLog({
      ...base,
      window: "season",
      teammates: ["Eden Brooks"],
      teammateMode: "out",
    });
    const played = filterGameLog({
      ...base,
      window: "season",
      teammates: ["Eden Brooks"],
      teammateMode: "played",
    });
    expect(out.map((game) => game.date_et).sort()).toEqual([...zeroDates].sort());
    expect(played.every((game) => !zeroDates.includes(game.date_et))).toBe(true);
    expect(played.length + out.length).toBe(season.length);

    const micahDates = new Set(micah.games.map((game) => game.date_et));
    const missing = casey.games.filter((game) => !micahDates.has(game.date_et)).map((game) => game.date_et);
    expect(missing.length).toBeGreaterThan(0);
    const micahOut = filterGameLog({
      ...base,
      window: "season",
      teammates: ["Micah Lang"],
      teammateMode: "out",
    });
    expect(micahOut.map((game) => game.date_et).sort()).toEqual([...missing].sort());
  });
});

describe("the adjustable line", () => {
  it("starts at the posted line", () => {
    expect(lineToStart(26, 31.2)).toBe(26);
  });

  it.each([
    [3.4, 3.5],
    [3, 3.5],
    [2.9, 2.5],
    [0.2, 0.5],
    [0, 0.5],
  ])("without a posted line, a projection of %s starts at %s", (prediction, line) => {
    expect(lineToStart(null, prediction)).toBe(line);
  });

  it("moves by half a point and stops at 0.5", () => {
    expect(moveLine(26.5, "up")).toBe(27);
    expect(moveLine(26.5, "down")).toBe(26);
    expect(moveLine(1, "down")).toBe(0.5);
    expect(moveLine(0.5, "down")).toBe(0.5);
  });
});

describe("the chart scale", () => {
  it("leaves room above the tallest bar or the line, whichever is higher", () => {
    expect(chartScale([10, 20], 12.5).top).toBeCloseTo(23);
    expect(chartScale([10, 20], 40).top).toBeCloseTo(46);
    expect(chartScale([0, 0], 0.5).top).toBeCloseTo(1.15);
  });

  it.each([
    [[3], 0.5, [0, 1, 2, 3]],
    [[7], 2.5, [0, 5]],
    [[33], 26.5, [0, 10, 20, 30]],
    [[70], 40.5, [0, 20, 40, 60, 80]],
  ])("marks %s at line %s with round numbers", (values, line, ticks) => {
    expect(chartScale(values, line).ticks.map(({ value }) => value)).toEqual(ticks);
  });

  it("drops the label of a mark that the line's own label would cover", () => {
    const labels = (line: number): number[] =>
      chartScale([33], line)
        .ticks.filter(({ labelled }) => labelled)
        .map(({ value }) => value);
    expect(labels(26.5)).toEqual([0, 10, 20, 30]);
    expect(labels(29.5)).toEqual([0, 10, 20]);
    expect(labels(20)).toEqual([0, 10, 30]);
  });
});

describe("teammates", () => {
  function person(name: string, minutes: number[]): GamelogPlayer {
    return {
      player: name,
      position: "G",
      games: minutes.map((played, index) => ({ ...row(`2026-11-0${index + 1}`, 10), minutes: played })),
    };
  }
  const roster = [person("Me", [30, 30]), person("Bench", [5, 0]), person("Star", [36, 34]), person("Never", [0, 0]), person("Also", [2, 3])];

  it("puts the ones who play most first and leaves out the ones who never played", () => {
    expect(rankTeammates(roster, "Me")).toEqual(["Star", "Also", "Bench"]);
  });

  it("counts the shown games a teammate missed", () => {
    const games = roster[0]?.games ?? [];
    expect(missedGames(roster, "Bench", games)).toBe(1);
    expect(missedGames(roster, "Star", games)).toBe(0);
    expect(missedGames(roster, "Bench", games.slice(0, 1))).toBe(0);
  });
});

describe("filter summary", () => {
  it("lists each opponent faced once, in order", () => {
    const games = ["NYK", "BOS", "NYK", "ATL"].map((opponent, index) => row(`2026-11-0${index + 1}`, 10, true, opponent));
    const missed = { ...row("2026-11-09", 0, true, "MIA"), minutes: 0 };
    expect(opponentsFaced([...games, missed])).toEqual(["ATL", "BOS", "NYK"]);
  });

  it("names every active filter, and not the range", () => {
    expect(activeFilters({ ...DEFAULT_CHOICES, window: "season" })).toEqual([]);
    expect(
      activeFilters({
        window: "l5",
        venue: "away",
        role: "bench",
        opponent: "BOS",
        teammates: ["Eden Brooks", "Micah Lang"],
        teammateMode: "out",
      }),
    ).toEqual(["Away", "Bench", "vs BOS", "Eden Brooks + Micah Lang out"]);
    expect(activeFilters({ ...DEFAULT_CHOICES, venue: "home", role: "starter" })).toEqual(["Home", "Starter"]);
    expect(activeFilters({ ...DEFAULT_CHOICES, teammates: ["A", "B", "C"], teammateMode: "played" })).toEqual([
      "3 teammates playing",
    ]);
  });

  it("does not count teammates until Playing or Out is chosen", () => {
    expect(activeFilters({ ...DEFAULT_CHOICES, teammates: ["Eden Brooks"] })).toEqual([]);
    expect(activeFilters({ ...DEFAULT_CHOICES, teammateMode: "out" })).toEqual([]);
  });
});
