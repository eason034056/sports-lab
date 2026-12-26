import type { Side } from "./derive";
import { MARKET_LABELS } from "./domain";
import type { Read } from "./reads";
import { isCalendarDate, type Game, type SnapshotPoint } from "./schema";

export const SLIP_STORAGE_KEY = "novig.slip";

const SNAPSHOTS = new Set<string>(["12h", "6h", "3h", "1h"]);

const SNAPSHOT_SUFFIX = /-(12h|6h|3h|1h)$/;

export type SlipLean = "Over" | "Under";

/** A pick as it was saved. Nothing on it changes when the board does. */
export type SlipItem = {
  /** From `stablePropId`, so it is the same at every snapshot. */
  propId: string;
  label: string;
  player?: string;
  market?: string;
  point?: SnapshotPoint;
  line?: number;
  lean?: SlipLean;
  prediction?: number;
  /** Projection minus line. The sign is the side we read, not the side the visitor chose. */
  edge?: number;
  team?: string;
  gameId?: string;
  matchup?: string;
  dateEt?: string;
};

/** Published IDs end in the snapshot, so the same prop gets a new ID four times a day. */
export function stablePropId(propId: string): string {
  return propId.replace(SNAPSHOT_SUFFIX, "");
}

export function sideOf(lean: SlipLean): Side {
  return lean === "Over" ? "over" : "under";
}

function text(value: unknown): string | undefined {
  if (typeof value !== "string") {
    return undefined;
  }
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : undefined;
}

function finite(value: unknown): number | undefined {
  return typeof value === "number" && Number.isFinite(value) ? value : undefined;
}

function snapshot(value: unknown): SnapshotPoint | undefined {
  if (typeof value === "string" && SNAPSHOTS.has(value)) {
    return value as SnapshotPoint;
  }
  return undefined;
}

function leanOf(value: unknown): SlipLean | undefined {
  if (value === "Over" || value === "over") {
    return "Over";
  }
  if (value === "Under" || value === "under") {
    return "Under";
  }
  return undefined;
}

function calendarDate(value: unknown): string | undefined {
  return typeof value === "string" && isCalendarDate(value) ? value : undefined;
}

function parseItem(value: unknown): SlipItem | null {
  if (typeof value !== "object" || value === null) {
    return null;
  }
  const record = value as Record<string, unknown>;
  const propId = text(record.propId);
  if (propId === undefined || typeof record.label !== "string") {
    return null;
  }
  const fields = {
    player: text(record.player),
    market: text(record.market),
    point: snapshot(record.point) ?? snapshot(record.snapshot),
    line: finite(record.line),
    lean: leanOf(record.lean),
    prediction: finite(record.prediction),
    edge: finite(record.edge),
    team: text(record.team),
    gameId: text(record.gameId) ?? text(record.game_id),
    matchup: text(record.matchup),
    dateEt: calendarDate(record.dateEt),
  } satisfies Partial<SlipItem>;
  const readable = Object.fromEntries(Object.entries(fields).filter(([, field]) => field !== undefined));
  return { propId: stablePropId(propId), label: record.label, ...readable };
}

function parseList(stored: string | null): unknown[] {
  try {
    const parsed: unknown = JSON.parse(stored ?? "[]");
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

/** Read the slip as any version of the site saved it. The last pick of a prop wins. */
export function parseSlip(stored: string | null): SlipItem[] {
  const items = new Map<string, SlipItem>();
  for (const entry of parseList(stored)) {
    const item = parseItem(entry);
    if (item) {
      items.set(item.propId, item);
    }
  }
  return [...items.values()];
}

export function slipItem({ prop, line, edge }: Read, side: Side, game: Game | undefined, dateEt: string): SlipItem {
  const market = MARKET_LABELS[prop.market];
  return {
    propId: stablePropId(prop.prop_id),
    label: `${prop.player} ${market}`,
    player: prop.player,
    market,
    point: prop.snapshot_point,
    line,
    lean: side === "over" ? "Over" : "Under",
    prediction: prop.prediction,
    edge,
    team: prop.team,
    gameId: prop.game_id,
    ...(game ? { matchup: `${game.away_abbr} @ ${game.home_abbr}` } : {}),
    dateEt,
  };
}
