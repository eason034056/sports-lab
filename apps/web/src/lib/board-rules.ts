import type { GateReport, MarketId } from "./schema";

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

export function openMarkets(_gate: GateReport | null): readonly MarketId[] {
  return OPEN_MARKET_IDS;
}
