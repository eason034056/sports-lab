import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

import {
  filterGameLog,
  formatHitRate,
  sideAgainstLine,
  summarizeGames,
  type GamelogPlayer,
  type LoggedGame,
} from "../src/lib/game-log";
import { gamelogSchema, type MarketId, type Position } from "../src/lib/schema";

type ContractRow = {
  player_id: number;
  player: string;
  position: Position;
  team: string;
  game_id: number;
  date_et: string;
  home_abbr: string;
  away_abbr: string;
  minutes: number;
  pts: number;
  reb: number;
  ast: number;
  fg3m: number;
  stl: number;
  blk: number;
};

type FormExpectation = {
  default_line: number;
  l10_hits: number;
  l10_unders: number;
  l10_pushes: number;
  l10_n: number;
  average: number;
  delta: number;
  form: string;
};

type ContractFile = {
  through: string;
  rows: ContractRow[];
  expected: {
    "Casey North": {
      l10_dates: string[];
      pts: FormExpectation;
      fg3m: FormExpectation;
      pra: FormExpectation;
    };
    "Eden Brooks": {
      l10_dates: string[];
      pts: FormExpectation;
    };
    "Nolan Peck": {
      dnp_dates: string[];
      outside_l10: string;
      l10_dates: string[];
      pts: FormExpectation;
      pra: FormExpectation;
    };
  };
};

const fixturePath = path.join(
  import.meta.dirname,
  "../../../packages/gamelog/tests/fixtures/synthetic/game-log-contract.json",
);
const fixture = JSON.parse(readFileSync(fixturePath, "utf8")) as ContractFile;

function logged(row: ContractRow): LoggedGame {
  const home = row.home_abbr === row.team;
  return {
    date_et: row.date_et,
    opponent: home ? row.away_abbr : row.home_abbr,
    home,
    minutes: row.minutes,
    stats: {
      pts: row.pts,
      reb: row.reb,
      ast: row.ast,
      fg3m: row.fg3m,
      stl: row.stl,
      blk: row.blk,
      pr: row.pts + row.reb,
      pa: row.pts + row.ast,
      ra: row.reb + row.ast,
      pra: row.pts + row.reb + row.ast,
    },
  };
}

function defaultLine(values: number[]): number {
  const mean = values.reduce((sum, value) => sum + value, 0) / values.length;
  return Math.round(mean * 2) / 2;
}

function rosterFor(team: string): GamelogPlayer[] {
  const names = [...new Set(fixture.rows.filter((row) => row.team === team).map((row) => row.player))];
  return names.map((name) => {
    const rows = fixture.rows.filter((row) => row.team === team && row.player === name);
    const position = rows[0]?.position;
    if (!position) {
      throw new Error(`missing position for ${name}`);
    }
    return {
      player: name,
      position,
      games: rows.map(logged),
    };
  });
}

function l10(player: GamelogPlayer, roster: readonly GamelogPlayer[]): LoggedGame[] {
  return filterGameLog({
    games: player.games,
    window: "l10",
    venue: "all",
    role: "all",
    opponent: null,
    roster,
    teammates: [],
    teammateMode: "any",
  });
}

function expectForm(games: readonly LoggedGame[], market: MarketId, expected: FormExpectation): void {
  const line = defaultLine(games.map((game) => game.stats[market]));
  const summary = summarizeGames(games, market, line);
  expect(line).toBe(expected.default_line);
  expect(summary.overs).toBe(expected.l10_hits);
  expect(summary.unders).toBe(expected.l10_unders);
  expect(summary.pushes).toBe(expected.l10_pushes);
  expect(summary.count).toBe(expected.l10_n);
  expect(summary.average).toBe(expected.average);
  expect(summary.delta).toBe(expected.delta);
  expect(formatHitRate(summary.overs, summary.count)).toBe(expected.form);
}

describe("game log contract with the publisher", () => {
  const roster = rosterFor("NYK");
  const parsed = gamelogSchema.parse({
    through: fixture.through,
    team: "NYK",
    players: roster,
  });
  const casey = parsed.players.find((player) => player.player === "Casey North");
  const eden = parsed.players.find((player) => player.player === "Eden Brooks");
  const micah = parsed.players.find((player) => player.player === "Micah Lang");
  if (!casey || !eden || !micah) {
    throw new Error("contract roster is missing a player");
  }

  it("scores L10 at the default line, including pushes and a short window", () => {
    const caseyWindow = l10(casey, parsed.players);
    expect(caseyWindow.map((game) => game.date_et)).toEqual(fixture.expected["Casey North"].l10_dates);
    expect(caseyWindow.some((game) => game.minutes === 0)).toBe(false);
    expect(casey.games.some((game) => game.minutes === 0 && game.stats.pts === 99)).toBe(true);
    expectForm(caseyWindow, "pts", fixture.expected["Casey North"].pts);
    expectForm(caseyWindow, "fg3m", fixture.expected["Casey North"].fg3m);
    expectForm(caseyWindow, "pra", fixture.expected["Casey North"].pra);
    expect(sideAgainstLine(3, 3)).toBe("push");
    expect(sideAgainstLine(22, 17.5)).toBe("over");
    expect(sideAgainstLine(10, 17.5)).toBe("under");

    const edenWindow = l10(eden, parsed.players);
    expect(edenWindow.map((game) => game.date_et)).toEqual(fixture.expected["Eden Brooks"].l10_dates);
    expect(edenWindow.length).toBeLessThan(10);
    expectForm(edenWindow, "pts", fixture.expected["Eden Brooks"].pts);
  });

  it("treats a zero-minute teammate and a missing date as did not play", () => {
    const base = {
      games: casey.games,
      window: "season" as const,
      venue: "all" as const,
      role: "all" as const,
      opponent: null,
      roster: parsed.players,
    };
    const edenOut = filterGameLog({
      ...base,
      teammates: ["Eden Brooks"],
      teammateMode: "out",
    });
    const edenPlayed = filterGameLog({
      ...base,
      teammates: ["Eden Brooks"],
      teammateMode: "played",
    });
    expect(edenOut.map((game) => game.date_et)).toContain("2026-11-10");
    expect(edenOut.map((game) => game.date_et)).toContain("2026-11-09");
    expect(edenPlayed.map((game) => game.date_et)).toEqual(["2026-11-06", "2026-11-05", "2026-11-04"]);
    const micahOut = filterGameLog({
      ...base,
      teammates: ["Micah Lang"],
      teammateMode: "out",
    });
    expect(micahOut.map((game) => game.date_et)).toContain("2026-11-08");
    expect(micahOut.map((game) => game.date_et)).not.toContain("2026-11-10");
  });

  it("skips zero-minute games inside the latest ten and still sees those DNPs", () => {
    const nolan = parsed.players.find((player) => player.player === "Nolan Peck");
    if (!nolan) {
      throw new Error("contract roster is missing Nolan Peck");
    }
    const expected = fixture.expected["Nolan Peck"];
    const newest = [...nolan.games].sort((left, right) => (left.date_et < right.date_et ? 1 : -1));
    const dnpInside = newest
      .slice(0, 10)
      .filter((game) => game.minutes === 0)
      .map((game) => game.date_et);
    expect(dnpInside).toEqual(expected.dnp_dates);

    const windowed = l10(nolan, parsed.players);
    expect(windowed.map((game) => game.date_et)).toEqual(expected.l10_dates);
    expect(windowed.some((game) => game.minutes === 0)).toBe(false);
    expect(windowed.map((game) => game.date_et)).not.toContain(expected.outside_l10);
    expectForm(windowed, "pts", expected.pts);
    expectForm(windowed, "pra", expected.pra);

    const last5 = filterGameLog({
      games: nolan.games,
      window: "l5",
      venue: "all",
      role: "all",
      opponent: null,
      roster: parsed.players,
      teammates: [],
      teammateMode: "any",
    });
    expect(last5.map((game) => game.date_et)).toEqual(expected.l10_dates.slice(0, 5));
    expect(last5.some((game) => expected.dnp_dates.includes(game.date_et))).toBe(false);

    const season = filterGameLog({
      games: nolan.games,
      window: "season",
      venue: "all",
      role: "all",
      opponent: null,
      roster: parsed.players,
      teammates: [],
      teammateMode: "any",
    });
    expect(season).toHaveLength(11);
    expect(season.some((game) => game.minutes === 0)).toBe(false);
    for (const date of expected.dnp_dates) {
      expect(season.map((game) => game.date_et)).not.toContain(date);
    }

    const againstBoston = filterGameLog({
      games: nolan.games,
      window: "season",
      venue: "all",
      role: "all",
      opponent: "BOS",
      roster: parsed.players,
      teammates: [],
      teammateMode: "any",
    });
    expect(againstBoston).toHaveLength(2);
    expect(againstBoston.map((game) => game.date_et)).toEqual(["2026-11-11", "2026-11-09"]);
    expect(againstBoston.some((game) => game.minutes === 0)).toBe(false);
    for (const date of expected.dnp_dates) {
      expect(againstBoston.map((game) => game.date_et)).not.toContain(date);
    }

    const nolanOut = filterGameLog({
      games: casey.games,
      window: "season",
      venue: "all",
      role: "all",
      opponent: null,
      roster: parsed.players,
      teammates: ["Nolan Peck"],
      teammateMode: "out",
    });
    expect(nolanOut.map((game) => game.date_et)).toEqual(expect.arrayContaining(expected.dnp_dates));
    expect(nolanOut.map((game) => game.date_et)).not.toContain("2026-11-11");
  });

  it("keeps home and away on the published game", () => {
    const home = casey.games.find((game) => game.date_et === "2026-11-10");
    const away = casey.games.find((game) => game.date_et === "2026-11-09");
    expect(home).toMatchObject({ home: true, opponent: "BOS", minutes: 30, stats: { pts: 22, pra: 34 } });
    expect(away).toMatchObject({ home: false, opponent: "BOS" });
  });
});
