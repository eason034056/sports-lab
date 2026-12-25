import { resolveSnapshot, roundTenth } from "./derive";
import {
  gamePointSchema,
  gamelogSchema,
  gateReportSchema,
  marketSchema,
  slateSchema,
  type BookQuote,
  type Freshness,
  type GamePoint,
  type Gamelog,
  type GateReport,
  type MarketId,
  type Position,
  type Prop,
  type Slate,
  type SnapshotPoint,
} from "./schema";

const AS_OF = "2026-11-10T14:42:00.000Z";
const POSTED_POINTS: readonly SnapshotPoint[] = ["12h", "6h", "3h"];
const POSTED_POINTS_BY_GAME: Readonly<Record<string, readonly SnapshotPoint[]>> = {
  "syn-cle-orl": ["12h", "6h", "3h", "1h"],
  "syn-sas-dal": ["12h", "6h"],
};

type Seed = {
  player: string;
  team: string;
  position: Position;
  gameId: string;
  base: Record<MarketId, number>;
  lastTen?: { hits: number; n: number };
};

function base(
  pts: number,
  reb: number,
  ast: number,
  fg3m: number,
  stl: number,
  blk: number,
): Record<MarketId, number> {
  return {
    pts,
    reb,
    ast,
    fg3m,
    stl,
    blk,
    pr: roundTenth(pts + reb),
    pa: roundTenth(pts + ast),
    ra: roundTenth(reb + ast),
    pra: roundTenth(pts + reb + ast),
  };
}

const SEEDS: readonly Seed[] = [
  { player: "Casey North", team: "NYK", position: "G", gameId: "syn-bos-nyk", base: base(27.5, 3.5, 7.5, 2.5, 1.5, 0.5) },
  { player: "Riley West", team: "BOS", position: "G", gameId: "syn-bos-nyk", base: base(26.5, 6.5, 4.5, 2.5, 1.5, 0.5) },
  { player: "Jordan Hale", team: "CLE", position: "F", gameId: "syn-cle-orl", base: base(24.5, 4.5, 5.5, 3.5, 1.5, 0.5) },
  { player: "Morgan Peak", team: "ORL", position: "C", gameId: "syn-cle-orl", base: base(18.5, 9.5, 3.5, 0.5, 0.5, 1.5) },
  { player: "Alexander Kingsley-Rowan", team: "ORL", position: "F", gameId: "syn-cle-orl", base: base(15.5, 6.5, 2.5, 1.5, 0.5, 0.5), lastTen: { hits: 3, n: 4 } },
  { player: "Quinn Vale", team: "LAL", position: "G-F", gameId: "syn-lal-okc", base: base(22.5, 5.5, 4.5, 1.5, 1.5, 0.5) },
  { player: "Avery Stone", team: "OKC", position: "F-C", gameId: "syn-lal-okc", base: base(18.5, 8.5, 2.5, 0.5, 0.5, 2.5) },
  { player: "Blake Rowan", team: "DEN", position: "C", gameId: "syn-den-min", base: base(29.5, 12.5, 10.5, 1.5, 1.5, 0.5) },
  { player: "Drew Lane", team: "MIN", position: "G", gameId: "syn-den-min", base: base(27.5, 5.5, 4.5, 3.5, 1.5, 0.5) },
  { player: "Sam Ortiz", team: "SAS", position: "F", gameId: "syn-sas-dal", base: base(20.5, 6.5, 4.5, 1.5, 1.5, 1.5) },
  { player: "Taylor Moss", team: "DAL", position: "G", gameId: "syn-sas-dal", base: base(19.5, 3.5, 6.5, 1.5, 1.5, 0.5) },
  { player: "Reese Cole", team: "GSW", position: "G", gameId: "syn-gsw-phx", base: base(26.5, 4.5, 5.5, 4.5, 1.5, 0.5) },
  { player: "Jamie Shore", team: "PHX", position: "F", gameId: "syn-gsw-phx", base: base(26.5, 4.5, 7.5, 2.5, 1.5, 0.5) },
];

const GAMES = [
  { game_id: "syn-cle-orl", away_abbr: "CLE", home_abbr: "ORL", away_name: "Cavaliers", home_name: "Magic", tip_et: "7:00 PM" },
  { game_id: "syn-bos-nyk", away_abbr: "BOS", home_abbr: "NYK", away_name: "Celtics", home_name: "Knicks", tip_et: "7:30 PM" },
  { game_id: "syn-lal-okc", away_abbr: "LAL", home_abbr: "OKC", away_name: "Lakers", home_name: "Thunder", tip_et: "8:00 PM" },
  { game_id: "syn-den-min", away_abbr: "DEN", home_abbr: "MIN", away_name: "Nuggets", home_name: "Timberwolves", tip_et: "8:00 PM" },
  { game_id: "syn-sas-dal", away_abbr: "SAS", home_abbr: "DAL", away_name: "Spurs", home_name: "Mavericks", tip_et: "8:30 PM" },
  { game_id: "syn-gsw-phx", away_abbr: "GSW", home_abbr: "PHX", away_name: "Warriors", home_name: "Suns", tip_et: "10:00 PM" },
] as const;

function slug(player: string): string {
  return player.toLowerCase().replace(/[^a-z]+/g, "-").replace(/(^-|-$)/g, "");
}

function unpostedPlayer(player: string): boolean {
  return player === "Reese Cole" || player === "Jamie Shore";
}

function ruledOut(player: string, point: SnapshotPoint): boolean {
  return player === "Morgan Peak" && point === "1h";
}

type Override = Pick<Prop, "prediction" | "line"> &
  Partial<Pick<Prop, "l10_hits" | "l10_pushes" | "std_10">>;

function override(point: SnapshotPoint, player: string, market: MarketId): Override | null {
  if (point === "3h" && player === "Drew Lane" && market === "pts") {
    return { prediction: 22, line: 27.5 };
  }
  if (point === "3h" && player === "Casey North" && market === "pts") {
    return { prediction: 31, line: 26.5, std_10: 6 };
  }
  if (point === "3h" && player === "Blake Rowan" && market === "ast") {
    return { prediction: 12, line: 8.5 };
  }
  if (point === "12h" && player === "Casey North" && market === "pts") {
    return { prediction: 32, line: 26.5 };
  }
  if (point === "12h" && player === "Drew Lane" && market === "pts") {
    return { prediction: 27, line: 27.5 };
  }
  if (point === "6h" && player === "Avery Stone" && market === "reb") {
    return { prediction: 14, line: 9.5 };
  }
  if (player === "Casey North" && market === "fg3m") {
    return { prediction: 3.5, line: null };
  }
  if (player === "Riley West" && market === "reb") {
    return { prediction: 7, line: point === "12h" ? 5.5 : point === "6h" ? 6.5 : 7.5 };
  }
  if (player === "Sam Ortiz" && market === "pts") {
    return point === "12h" ? { prediction: 21, line: 20.5 } : { prediction: 19.5, line: 20.5 };
  }
  if (player === "Quinn Vale" && market === "reb") {
    return { prediction: 5.5, line: 5, l10_hits: 4, l10_pushes: 2 };
  }
  if (player === "Avery Stone" && market === "blk") {
    return { prediction: 2.5, line: 2, l10_hits: 0, l10_pushes: 10, std_10: 0 };
  }
  return null;
}

function hitsFor(prediction: number, line: number | null): number {
  if (line === null) {
    return 4;
  }
  if (prediction - line < 0) {
    return 3;
  }
  return 7;
}

function spreadFor(prediction: number): number {
  return Math.round(Math.max(0.77 * Math.sqrt(prediction), 0.3 * prediction) * 1000) / 1000;
}

function buildProps(): Prop[] {
  const props: Prop[] = [];
  for (const seed of SEEDS) {
    for (const market of marketSchema.options) {
      for (const point of POSTED_POINTS_BY_GAME[seed.gameId] ?? POSTED_POINTS) {
        if (ruledOut(seed.player, point)) {
          continue;
        }
        const stat = seed.base[market];
        const replaced = override(point, seed.player, market);
        const prediction = replaced?.prediction ?? stat;
        const line = unpostedPlayer(seed.player) ? null : (replaced ? replaced.line : Math.max(0.5, roundTenth(stat - 0.5)));
        props.push({
          prop_id: `${slug(seed.player)}-${market}-${point}`,
          game_id: seed.gameId,
          snapshot_point: point,
          player: seed.player,
          team: seed.team,
          position: seed.position,
          market,
          prediction,
          line,
          l10_hits: replaced?.l10_hits ?? seed.lastTen?.hits ?? hitsFor(prediction, line),
          l10_n: seed.lastTen?.n ?? 10,
          l10_pushes: replaced?.l10_pushes ?? 0,
          std_10: replaced?.std_10 ?? spreadFor(prediction),
          as_of: AS_OF,
        });
      }
    }
  }
  return props;
}

let slateCache: Slate | null = null;

export function syntheticSlate(): Slate {
  if (slateCache) {
    return slateCache;
  }
  slateCache = slateSchema.parse({
    sample: true,
    date_et: "2026-11-10",
    as_of: AS_OF,
    freshness: { kind: "fresh" },
    games: GAMES,
    props: buildProps(),
  });
  return slateCache;
}

const ROSTERS: Record<string, readonly { player: string; position: Position }[]> = {
  NYK: [
    { player: "Casey North", position: "G" },
    { player: "Eden Brooks", position: "F" },
    { player: "Micah Lang", position: "C" },
  ],
  BOS: [
    { player: "Riley West", position: "G" },
    { player: "Parker Ellis", position: "G-F" },
    { player: "Noel Grant", position: "F" },
  ],
  CLE: [
    { player: "Jordan Hale", position: "F" },
    { player: "Rowan Peck", position: "G" },
    { player: "Sasha Quinn", position: "C" },
  ],
  ORL: [
    { player: "Morgan Peak", position: "C" },
    { player: "Hayden Voss", position: "G" },
    { player: "Jules Kerr", position: "F" },
    { player: "Alexander Kingsley-Rowan", position: "F" },
  ],
  LAL: [
    { player: "Quinn Vale", position: "G-F" },
    { player: "Remy Cho", position: "G" },
    { player: "Ellis Navarro", position: "F-C" },
  ],
  OKC: [
    { player: "Avery Stone", position: "F-C" },
    { player: "Nico Pell", position: "G" },
    { player: "Ari Santos", position: "F" },
  ],
  DEN: [
    { player: "Blake Rowan", position: "C" },
    { player: "Harper Quill", position: "G" },
    { player: "Owen Brice", position: "F" },
  ],
  MIN: [
    { player: "Drew Lane", position: "G" },
    { player: "Skye Harlow", position: "F" },
    { player: "Benji Frost", position: "C" },
  ],
  SAS: [
    { player: "Sam Ortiz", position: "F" },
    { player: "Rio Palmer", position: "G" },
    { player: "Alexis Dunn", position: "C" },
  ],
  DAL: [
    { player: "Taylor Moss", position: "G" },
    { player: "Finley Cruz", position: "F" },
    { player: "Marlow Dean", position: "C" },
  ],
  GSW: [
    { player: "Reese Cole", position: "G" },
    { player: "Shiloh Beck", position: "F" },
    { player: "Andi Voss", position: "C" },
  ],
  PHX: [
    { player: "Jamie Shore", position: "F" },
    { player: "Logan Ives", position: "G" },
    { player: "Reagan Cho", position: "C" },
  ],
};

const FALLBACK_ROSTER: readonly { player: string; position: Position }[] = [
  { player: "Sample North", position: "G" },
  { player: "Sample Brooks", position: "F" },
  { player: "Sample Lang", position: "C" },
];

const RIVALS: Record<string, string> = {
  NYK: "BOS",
  BOS: "NYK",
  CLE: "ORL",
  ORL: "CLE",
  LAL: "OKC",
  OKC: "LAL",
  DEN: "MIN",
  MIN: "DEN",
  SAS: "DAL",
  DAL: "SAS",
  GSW: "PHX",
  PHX: "GSW",
};

const TEAM_ABBRS = ["NYK", "BOS", "CLE", "ORL", "LAL", "OKC", "DEN", "MIN", "SAS", "DAL", "GSW", "PHX"] as const;

const H2H_INDEXES = new Set([2, 7, 14, 21]);

const BOOK_SPECS = [
  { bookmaker: "DraftKings", delta: 0, over: -115, under: -105 },
  { bookmaker: "FanDuel", delta: 0.5, over: -108, under: -112 },
  { bookmaker: "BetMGM", delta: 0, over: -110, under: -110 },
  { bookmaker: "Caesars", delta: -0.5, over: 100, under: -120 },
  { bookmaker: "ESPN BET", delta: 0, over: -102, under: -118 },
] as const;

function bookLine(line: number, delta: number): number {
  if (line < 1) {
    return line;
  }
  const next = roundTenth(line + delta);
  return next > 0 ? next : line;
}

export function booksFor(line: number | null): BookQuote[] {
  if (line === null) {
    return [];
  }
  return BOOK_SPECS.map((spec) => ({
    bookmaker: spec.bookmaker,
    line: bookLine(line, spec.delta),
    over_odds: spec.over,
    under_odds: spec.under,
  }));
}

export function syntheticGamePoint(gameId: string, point: SnapshotPoint): GamePoint {
  const slate = syntheticSlate();
  const game = slate.games.find((item) => item.game_id === gameId) ?? slate.games[0];
  if (!game) {
    throw new Error("synthetic slate has no games");
  }
  const resolved = resolveSnapshot(
    slate.props.filter((prop) => prop.game_id === game.game_id),
    point,
  );
  const freshness: Freshness =
    resolved.kind === "exact"
      ? { kind: "fresh" }
      : {
          kind: "stale",
          reason: `The ${point} run missed.`,
          requested_point: point,
          served_point: resolved.kind === "fallback" ? resolved.served : "12h",
          served_date_et: slate.date_et,
        };
  return gamePointSchema.parse({
    sample: true,
    game_id: game.game_id,
    date_et: slate.date_et,
    snapshot_point: point,
    as_of: slate.as_of,
    freshness,
    away_abbr: game.away_abbr,
    home_abbr: game.home_abbr,
    away_name: game.away_name,
    home_name: game.home_name,
    tip_et: game.tip_et,
    props: resolved.props.map((prop) => ({
      ...prop,
      snapshot_point: point,
      books: booksFor(prop.line),
    })),
  });
}

export function syntheticGate(): GateReport {
  const cells = [];
  for (const market of marketSchema.options) {
    for (const point of ["12h", "6h", "3h", "1h"] as const) {
      const missed = market === "pts" && point === "1h";
      cells.push({
        market,
        snapshot_point: point,
        passed: !missed,
        n: missed ? 0 : 40,
        hit_rate: missed ? null : 0.55,
      });
    }
  }
  return gateReportSchema.parse({
    sample: true,
    as_of: AS_OF,
    cells,
  });
}

type LogStats = {
  pts: number;
  reb: number;
  ast: number;
  fg3m: number;
  stl: number;
  blk: number;
  pr: number;
  pa: number;
  ra: number;
  pra: number;
};

function daysBefore(through: string, days: number): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(through);
  if (!match) {
    return "2026-01-01";
  }
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const utc = new Date(Date.UTC(year, month - 1, day));
  utc.setUTCDate(utc.getUTCDate() - days);
  const y = utc.getUTCFullYear();
  const m = String(utc.getUTCMonth() + 1).padStart(2, "0");
  const d = String(utc.getUTCDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

function saltOf(name: string): number {
  let sum = 0;
  for (const char of name) {
    sum += char.charCodeAt(0);
  }
  return sum;
}

function statsFor(index: number, salt: number): LogStats {
  const pts = 12 + ((index * 3 + salt) % 24);
  const reb = 1 + ((index + salt) % 12);
  const ast = 1 + ((index * 2 + salt) % 11);
  const fg3m = (index + salt) % 7;
  const stl = (index + salt) % 4;
  const blk = (index * 2 + salt) % 4;
  return {
    pts,
    reb,
    ast,
    fg3m,
    stl,
    blk,
    pr: pts + reb,
    pa: pts + ast,
    ra: reb + ast,
    pra: pts + reb + ast,
  };
}

function minutesFor(playerIndex: number, gameIndex: number): number | null {
  if (playerIndex >= 2 && (gameIndex === 4 || gameIndex === 16)) {
    return null;
  }
  if (playerIndex === 1 && gameIndex % 5 === 0) {
    return 0;
  }
  if (playerIndex === 0) {
    return 30 + (gameIndex % 8);
  }
  return 18 + (gameIndex % 10);
}

function starterFor(playerIndex: number, gameIndex: number, minutes: number): boolean | null {
  if (gameIndex > 20) {
    return null;
  }
  if (minutes === 0) {
    return false;
  }
  return playerIndex === 0 ? gameIndex % 8 !== 3 : gameIndex % 3 === 0;
}

export function syntheticGamelog(through: string, team: string): Gamelog {
  const roster = ROSTERS[team] ?? FALLBACK_ROSTER;
  const rival = RIVALS[team] ?? "BOS";
  const pool = TEAM_ABBRS.filter((abbr) => abbr !== team && abbr !== rival);
  const opponents = pool.length > 0 ? pool : ["BOS"];
  const players = roster.map((person, playerIndex) => {
    const games: {
      date_et: string;
      opponent: string;
      home: boolean;
      minutes: number;
      starter: boolean | null;
      stats: LogStats;
    }[] = [];
    for (let index = 1; index <= 24; index += 1) {
      const minutes = minutesFor(playerIndex, index);
      if (minutes === null) {
        continue;
      }
      const rotated = opponents[index % opponents.length] ?? rival;
      games.push({
        date_et: daysBefore(through, index),
        opponent: H2H_INDEXES.has(index) ? rival : rotated,
        home: index % 2 === 0,
        minutes,
        starter: starterFor(playerIndex, index, minutes),
        stats: statsFor(index, saltOf(person.player)),
      });
    }
    return {
      player: person.player,
      position: person.position,
      games,
    };
  });
  return gamelogSchema.parse({
    sample: true,
    through,
    team,
    players,
  });
}
