import type { MarketId } from "./schema";

export const OPEN_MARKET_IDS = [
  "pts",
  "reb",
  "ast",
  "fg3m",
  "stl",
  "blk",
  "pra",
  "pr",
  "pa",
  "ra",
] as const satisfies readonly MarketId[];
