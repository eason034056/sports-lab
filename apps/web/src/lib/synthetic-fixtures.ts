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
const POSTED_POINTS = ["12h", "6h", "3h"] as const satisfies readonly SnapshotPoint[];
const BOOKMAKERS = ["DraftKings", "FanDuel", "BetMGM", "Caesars", "ESPN BET"] as const;

type Seed = {
  player: string;
  team: string;
  position: Position;
  gameId: string;
  base: Record<MarketId, number>;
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

function override(
  point: SnapshotPoint,
  player: string,
  market: MarketId,
): { prediction: number; line: number | null } | null {
  if (point === "3h" && player === "Drew Lane" && market === "pts") {
    return { prediction: 22, line: 27.5 };
  }
  if (point === "3h" && player === "Casey North" && market === "pts") {
    return { prediction: 31, line: 26.5 };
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

function buildProps(): Prop[] {
  const props: Prop[] = [];
  for (const seed of SEEDS) {
    for (const market of marketSchema.options) {
      for (const point of POSTED_POINTS) {
        const stat = seed.base[market];
        const replaced = override(point, seed.player, market);
        const prediction = replaced?.prediction ?? stat;
        const line = unpostedPlayer(seed.player) ? null : (replaced ? replaced.line : roundTenth(stat - 0.5));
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
          l10_hits: hitsFor(prediction, line),
          l10_n: 10,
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

export function booksFor(line: number | null): BookQuote[] {
  return BOOKMAKERS.map((bookmaker) => ({
    bookmaker,
    line,
    over_odds: line === null ? null : -110,
    under_odds: line === null ? null : -110,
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

export function syntheticGamelog(through: string, team: string): Gamelog {
  return gamelogSchema.parse({
    sample: true,
    through,
    team,
    players: [
      {
        player: "Casey North",
        position: "G",
        games: [
          {
            date_et: "2026-11-08",
            opponent: "BOS",
            home: true,
            minutes: 34,
            stats: {
              pts: 30,
              reb: 4,
              ast: 8,
              fg3m: 3,
              stl: 1,
              blk: 0,
              pr: 34,
              pa: 38,
              ra: 12,
              pra: 42,
            },
          },
        ],
      },
    ],
  });
}
