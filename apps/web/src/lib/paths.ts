import type { EventOrigin } from "./event-query";
import type { MarketId, SnapshotPoint } from "./schema";

const GAME_ID = /^[A-Za-z0-9_-]{1,64}$/;
const TEAM = /^[A-Z]{2,4}$/;

export function eventHref(
  gameId: string,
  read?: { market: MarketId; player: string },
  from: EventOrigin = "today",
): string {
  const params = new URLSearchParams(read ? { gameId, market: read.market, player: read.player } : { gameId });
  if (from !== "today") {
    params.set("from", from);
  }
  return `/event/?${params.toString()}`;
}

export function latestSlatePath(): string {
  return "/data/v1/public/latest/slate.json";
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

export function gamelogPath(team: string): string {
  if (!TEAM.test(team)) {
    throw new Error(`invalid team: ${team}`);
  }
  return `/data/v1/public/latest/gamelog/${team}.json`;
}
