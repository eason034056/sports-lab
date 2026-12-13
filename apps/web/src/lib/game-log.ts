import { roundTenth } from "./derive";
import { isCalendarDate, type Gamelog, type MarketId } from "./schema";

export type GamelogPlayer = Gamelog["players"][number];
export type LoggedGame = GamelogPlayer["games"][number];

export const LOG_WINDOWS = ["l5", "l10", "l20", "season", "h2h"] as const;
export type LogWindow = (typeof LOG_WINDOWS)[number];

export const VENUE_FILTERS = ["all", "home", "away"] as const;
export type VenueFilter = (typeof VENUE_FILTERS)[number];

export const TEAMMATE_MODES = ["any", "played", "out"] as const;
export type TeammateMode = (typeof TEAMMATE_MODES)[number];

export type GameLogFilter = {
  games: readonly LoggedGame[];
  window: LogWindow;
  venue: VenueFilter;
  opponent: string;
  roster: readonly GamelogPlayer[];
  teammates: readonly string[];
  teammateMode: TeammateMode;
};

export type LogSide = "over" | "under" | "push";

export type LogSummary = {
  count: number;
  overs: number;
  unders: number;
  pushes: number;
  average: number | null;
  delta: number | null;
};

const WINDOW_SIZE: Record<"l5" | "l10" | "l20", number> = {
  l5: 5,
  l10: 10,
  l20: 20,
};

function byNewest(left: LoggedGame, right: LoggedGame): number {
  if (left.date_et === right.date_et) {
    return 0;
  }
  return left.date_et < right.date_et ? 1 : -1;
}

function applyWindow(games: readonly LoggedGame[], window: LogWindow, opponent: string): LoggedGame[] {
  const sorted = [...games].sort(byNewest);
  if (window === "season") {
    return sorted;
  }
  if (window === "h2h") {
    return sorted.filter((game) => game.opponent === opponent);
  }
  // Last 5/10/20 are played games. minutes === 0 stays on the roster for
  // playedOn, and is dropped here so a DNP cannot occupy a window slot.
  return sorted.filter((game) => game.minutes > 0).slice(0, WINDOW_SIZE[window]);
}

function applyVenue(games: readonly LoggedGame[], venue: VenueFilter): LoggedGame[] {
  if (venue === "home") {
    return games.filter((game) => game.home);
  }
  if (venue === "away") {
    return games.filter((game) => !game.home);
  }
  return [...games];
}

function playedOn(player: GamelogPlayer, dateEt: string): boolean {
  return player.games.some((game) => game.date_et === dateEt && game.minutes > 0);
}

function teammatePlayed(roster: readonly GamelogPlayer[], name: string, dateEt: string): boolean {
  const mate = roster.find((player) => player.player === name);
  if (!mate) {
    return false;
  }
  return playedOn(mate, dateEt);
}

function applyTeammates(
  games: readonly LoggedGame[],
  roster: readonly GamelogPlayer[],
  teammates: readonly string[],
  mode: TeammateMode,
): LoggedGame[] {
  if (mode === "any" || teammates.length === 0) {
    return [...games];
  }
  return games.filter((game) => {
    const flags = teammates.map((name) => teammatePlayed(roster, name, game.date_et));
    if (mode === "played") {
      return flags.every((flag) => flag);
    }
    return flags.every((flag) => !flag);
  });
}

export function filterGameLog(filter: GameLogFilter): LoggedGame[] {
  const windowed = applyWindow(filter.games, filter.window, filter.opponent);
  const placed = applyVenue(windowed, filter.venue);
  return applyTeammates(placed, filter.roster, filter.teammates, filter.teammateMode);
}

export function chronological(games: readonly LoggedGame[]): LoggedGame[] {
  return [...games].sort((left, right) => {
    if (left.date_et === right.date_et) {
      return 0;
    }
    return left.date_et < right.date_et ? -1 : 1;
  });
}

export function sideAgainstLine(value: number, line: number): LogSide {
  if (value > line) {
    return "over";
  }
  if (value < line) {
    return "under";
  }
  return "push";
}

export function summarizeGames(games: readonly LoggedGame[], market: MarketId, line: number | null): LogSummary {
  if (games.length === 0) {
    return { count: 0, overs: 0, unders: 0, pushes: 0, average: null, delta: null };
  }
  let total = 0;
  let overs = 0;
  let unders = 0;
  let pushes = 0;
  for (const game of games) {
    const value = game.stats[market];
    total += value;
    if (line === null) {
      continue;
    }
    const side = sideAgainstLine(value, line);
    if (side === "over") {
      overs += 1;
    } else if (side === "under") {
      unders += 1;
    } else {
      pushes += 1;
    }
  }
  const mean = total / games.length;
  return {
    count: games.length,
    overs,
    unders,
    pushes,
    average: roundTenth(mean),
    delta: line === null ? null : roundTenth(mean - line),
  };
}

export function dnpTeammates(roster: readonly GamelogPlayer[], player: string, dateEt: string): string[] {
  return roster
    .filter((mate) => mate.player !== player && !playedOn(mate, dateEt))
    .map((mate) => mate.player);
}

export function formatHitRate(hits: number, total: number): string {
  if (total <= 0) {
    return "0/0";
  }
  const pct = Math.round((hits / total) * 100);
  return `${hits}/${total} · ${pct}%`;
}

export function formatLogDate(dateEt: string): string {
  if (!isCalendarDate(dateEt)) {
    return dateEt;
  }
  const date = new Date(`${dateEt}T12:00:00-05:00`);
  return new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    timeZone: "America/New_York",
  }).format(date);
}

export function formatLogTick(dateEt: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dateEt);
  if (!match) {
    return dateEt;
  }
  return `${Number(match[2])}/${Number(match[3])}`;
}

export function formatMatchup(home: boolean, opponent: string): string {
  return home ? `vs ${opponent}` : `@ ${opponent}`;
}

export function formatMinutes(minutes: number): string {
  if (!Number.isFinite(minutes)) {
    return "0";
  }
  if (Number.isInteger(minutes)) {
    return String(minutes);
  }
  return minutes.toFixed(1);
}
