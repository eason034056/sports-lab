import { marketSchema, type Game, type MarketId, type Slate } from "./schema";

export type EventQuery = {
  gameId: string | null;
  player: string | null;
  market: MarketId | null;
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
  return {
    gameId: present(params.get("gameId")) ?? present(params.get("game")),
    player: present(params.get("player")),
    market: market.success ? market.data : null,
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
