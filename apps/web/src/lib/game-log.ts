import { roundTenth } from "./derive";
import { isCalendarDate, type Gamelog, type MarketId } from "./schema";

export type GamelogPlayer = Gamelog["players"][number];
export type LoggedGame = GamelogPlayer["games"][number];

export const LOG_WINDOWS = ["l5", "l10", "l20", "season"] as const;
export type LogWindow = (typeof LOG_WINDOWS)[number];

export const VENUE_FILTERS = ["all", "home", "away"] as const;
export type VenueFilter = (typeof VENUE_FILTERS)[number];

export const ROLE_FILTERS = ["all", "starter", "bench"] as const;
export type RoleFilter = (typeof ROLE_FILTERS)[number];

export const TEAMMATE_MODES = ["any", "played", "out"] as const;
export type TeammateMode = (typeof TEAMMATE_MODES)[number];

export type LogChoices = {
  window: LogWindow;
  venue: VenueFilter;
  role: RoleFilter;
  opponent: string | null;
  teammates: readonly string[];
  teammateMode: TeammateMode;
};

export const DEFAULT_CHOICES: LogChoices = {
  window: "l10",
  venue: "all",
  role: "all",
  opponent: null,
  teammates: [],
  teammateMode: "any",
};

export type GameLogFilter = LogChoices & {
  games: readonly LoggedGame[];
  roster: readonly GamelogPlayer[];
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

function applyWindow(games: readonly LoggedGame[], window: LogWindow): LoggedGame[] {
  // Every window counts played games only. minutes === 0 stays on the
  // published roster so playedOn can still see a teammate DNP.
  const played = [...games].filter((game) => game.minutes > 0).sort(byNewest);
  if (window === "season") {
    return played;
  }
  return played.slice(0, WINDOW_SIZE[window]);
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

/** `starter` is null when no lineup was recorded. That is not a bench game. */
function applyRole(games: readonly LoggedGame[], role: RoleFilter): LoggedGame[] {
  if (role === "all") {
    return [...games];
  }
  return games.filter((game) => game.starter === (role === "starter"));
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
  const placed = applyVenue(applyWindow(filter.games, filter.window), filter.venue);
  const faced = placed.filter((game) => filter.opponent === null || game.opponent === filter.opponent);
  return applyTeammates(applyRole(faced, filter.role), filter.roster, filter.teammates, filter.teammateMode);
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

/** Teammates who have played this season, the ones with the most minutes first. */
export function rankTeammates(roster: readonly GamelogPlayer[], player: string): string[] {
  return roster
    .filter((mate) => mate.player !== player)
    .map((mate) => ({ name: mate.player, minutes: mate.games.reduce((total, game) => total + game.minutes, 0) }))
    .filter(({ minutes }) => minutes > 0)
    .sort((left, right) => right.minutes - left.minutes)
    .map(({ name }) => name);
}

export function missedGames(
  roster: readonly GamelogPlayer[],
  teammate: string,
  games: readonly LoggedGame[],
): number {
  return games.filter((game) => !teammatePlayed(roster, teammate, game.date_et)).length;
}

export function opponentsFaced(games: readonly LoggedGame[]): string[] {
  return [...new Set(games.filter((game) => game.minutes > 0).map((game) => game.opponent))].sort();
}

/** One short label for each filter that hides games. The window is not one of them. */
export function activeFilters(choices: LogChoices): string[] {
  const { venue, role, opponent, teammates, teammateMode } = choices;
  const labels: string[] = [];
  if (venue !== "all") {
    labels.push(venue === "home" ? "Home" : "Away");
  }
  if (role !== "all") {
    labels.push(role === "starter" ? "Starter" : "Bench");
  }
  if (opponent !== null) {
    labels.push(`vs ${opponent}`);
  }
  if (teammates.length > 0 && teammateMode !== "any") {
    const names = teammates.length > 2 ? `${teammates.length} teammates` : teammates.join(" + ");
    labels.push(`${names} ${teammateMode === "out" ? "out" : "playing"}`);
  }
  return labels;
}

const LINE_STEP = 0.5;

/** Without a posted line, start at the half point closest to the projection. */
export function lineToStart(line: number | null, prediction: number): number {
  return line ?? Math.floor(prediction) + LINE_STEP;
}

export function moveLine(line: number, direction: "up" | "down"): number {
  return Math.max(LINE_STEP, direction === "up" ? line + LINE_STEP : line - LINE_STEP);
}

export type ChartScale = {
  top: number;
  ticks: { value: number; labelled: boolean }[];
};

const HEADROOM = 1.15;
const TICK_STEPS = [1, 2, 5, 10, 20];
const MOST_INTERVALS = 4;

/** Closer to the line than this share of the chart, a tick label would sit under the line's label. */
const LABEL_CLEARANCE = 0.08;

export function chartScale(values: readonly number[], line: number): ChartScale {
  const top = Math.max(1, line, ...values) * HEADROOM;
  const step = TICK_STEPS.find((size) => top / size <= MOST_INTERVALS) ?? 20;
  const ticks = Array.from({ length: Math.floor(top / step) + 1 }, (_, index) => {
    const value = index * step;
    return { value, labelled: Math.abs(value - line) / top >= LABEL_CLEARANCE };
  });
  return { top, ticks };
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
