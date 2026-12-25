import type { MarketId, SnapshotPoint } from "./schema";

const DATE_ET = /^\d{4}-\d{2}-\d{2}$/;
const GAME_ID = /^[A-Za-z0-9_-]{1,64}$/;
const TEAM = /^[A-Z]{2,4}$/;

export function eventHref(gameId: string, read?: { market: MarketId; player: string }): string {
  const params = new URLSearchParams(read ? { gameId, market: read.market, player: read.player } : { gameId });
  return `/event/?${params.toString()}`;
}

export function latestSlatePath(): string {
  return "/data/v1/public/latest/slate.json";
}

export function slatePath(dateEt: string): string {
  if (!DATE_ET.test(dateEt)) {
    throw new Error(`invalid slate date: ${dateEt}`);
  }
  return `/data/v1/public/slates/${dateEt}.json`;
}

export function gamePointPath(gameId: string, point: SnapshotPoint): string {
  if (!GAME_ID.test(gameId)) {
    throw new Error(`invalid game id: ${gameId}`);
  }
  return `/data/v1/public/games/${gameId}/${point}.json`;
}

export function currentGamePointPath(gameId: string, point: SnapshotPoint): string {
  if (!GAME_ID.test(gameId)) {
    throw new Error(`invalid game id: ${gameId}`);
  }
  return `/data/v1/public/latest/games/${gameId}/${point}.json`;
}

export function gatePath(): string {
  return "/data/v1/public/gate.json";
}

export function gamelogPath(through: string, team: string): string {
  if (!DATE_ET.test(through)) {
    throw new Error(`invalid slate date: ${through}`);
  }
  if (!TEAM.test(team)) {
    throw new Error(`invalid team: ${team}`);
  }
  return `/data/v1/public/gamelog/${through}/${team}.json`;
}
