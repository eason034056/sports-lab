import { z } from "zod";

import { marketSchema, type Game, type MarketId, type Slate } from "./schema";

const eventOriginSchema = z.enum(["today", "picks"]);

/** The page a reader opened the game from. */
export type EventOrigin = z.infer<typeof eventOriginSchema>;

export type EventQuery = {
  gameId: string | null;
  player: string | null;
  market: MarketId | null;
  from: EventOrigin;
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
    from: eventOriginSchema.catch("today").parse(params.get("from")),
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
