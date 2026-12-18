import { MARKET_LABELS } from "./domain";
import type { MarketId, SnapshotPoint } from "./schema";

export const SLIP_STORAGE_KEY = "novig.slip";

const SNAPSHOTS = new Set<string>(["12h", "6h", "3h", "1h"]);

export type SlipLean = "Over" | "Under";

export type SlipItem = {
  propId: string;
  label: string;
  player?: string;
  market?: string;
  point?: SnapshotPoint;
  line?: number;
  lean?: SlipLean;
  prediction?: number;
  edge?: number;
  team?: string;
  gameId?: string;
  matchup?: string;
};

export type SlipDraft = {
  propId: string;
  player: string;
  market: MarketId;
  point: SnapshotPoint;
  prediction: number;
  team: string;
  gameId: string;
  line: number | null;
  edge: number | null;
  lean: "over" | "under" | "push" | null;
  matchup?: string;
};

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

function assignText(item: SlipItem, key: "player" | "market" | "team" | "gameId" | "matchup", value: string | undefined): void {
  if (value !== undefined) {
    item[key] = value;
  }
}

export function normalizeSlipItem(value: unknown): SlipItem | null {
  if (typeof value !== "object" || value === null) {
    return null;
  }
  const record = value as Record<string, unknown>;
  const propId = text(record.propId);
  if (propId === undefined || typeof record.label !== "string") {
    return null;
  }
  const item: SlipItem = { propId, label: record.label };
  assignText(item, "player", text(record.player));
  assignText(item, "market", text(record.market));
  assignText(item, "team", text(record.team));
  assignText(item, "gameId", text(record.gameId) ?? text(record.game_id));
  assignText(item, "matchup", text(record.matchup));
  const point = snapshot(record.point) ?? snapshot(record.snapshot);
  const line = finite(record.line);
  const prediction = finite(record.prediction);
  const edge = finite(record.edge);
  const lean = leanOf(record.lean);
  if (point !== undefined) {
    item.point = point;
  }
  if (line !== undefined) {
    item.line = line;
  }
  if (prediction !== undefined) {
    item.prediction = prediction;
  }
  if (edge !== undefined) {
    item.edge = edge;
  }
  if (lean !== undefined) {
    item.lean = lean;
  }
  return item;
}

export function buildSlipItem(input: SlipDraft): SlipItem {
  const market = MARKET_LABELS[input.market];
  const item: SlipItem = {
    propId: input.propId,
    label: `${input.player} ${market}`,
    player: input.player,
    market,
    point: input.point,
    prediction: input.prediction,
    team: input.team,
    gameId: input.gameId,
  };
  if (input.matchup !== undefined && input.matchup.length > 0) {
    item.matchup = input.matchup;
  }
  if (input.line !== null) {
    item.line = input.line;
  }
  if (input.edge !== null) {
    item.edge = input.edge;
  }
  if (input.lean === "over" || input.lean === "under") {
    item.lean = input.lean === "over" ? "Over" : "Under";
  }
  return item;
}
