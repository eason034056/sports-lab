import {
  marketSchema,
  snapshotPointSchema,
  type Game,
  type GamePoint,
  type MarketId,
  type Slate,
  type SnapshotPoint,
} from "./schema";

export type EventQuery = {
  gameId: string | null;
  player: string | null;
  market: MarketId | null;
  point: SnapshotPoint | null;
};

function present(value: string | null): string | null {
  if (value === null) {
    return null;
  }
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}

export function readEventQuery(params: URLSearchParams): EventQuery {
  const market = marketSchema.safeParse(params.get("market"));
  const point = snapshotPointSchema.safeParse(params.get("point"));
  return {
    gameId: present(params.get("gameId")) ?? present(params.get("game")),
    player: present(params.get("player")),
    market: market.success ? market.data : null,
    point: point.success ? point.data : null,
  };
}

export function findSlateGame(
  slate: Slate,
  gameId: string | null,
): { kind: "found"; game: Game } | { kind: "missing"; gameId: string } {
  const first = slate.games[0];
  if (!first) {
    return { kind: "missing", gameId: gameId ?? "" };
  }
  if (gameId === null) {
    return { kind: "found", game: first };
  }
  const game = slate.games.find((item) => item.game_id === gameId);
  if (!game) {
    return { kind: "missing", gameId };
  }
  return { kind: "found", game };
}

export function staleSnapshotCopy(point: SnapshotPoint, gamePoint: GamePoint): string | null {
  if (gamePoint.snapshot_point !== point || gamePoint.freshness.kind !== "stale") {
    return null;
  }
  const freshness = gamePoint.freshness;
  return `Stale fallback. ${freshness.reason} Showing ${freshness.served_point} from ${freshness.served_date_et}.`;
}

export function renderedSnapshotPoint(point: SnapshotPoint, gamePoint: GamePoint): SnapshotPoint {
  if (gamePoint.snapshot_point === point && gamePoint.freshness.kind === "stale") {
    return gamePoint.freshness.served_point;
  }
  return point;
}
