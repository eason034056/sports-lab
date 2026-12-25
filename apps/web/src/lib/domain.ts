import { positionSchema, snapshotPointSchema, type MarketId } from "./schema";

export const SNAPSHOT_POINTS = snapshotPointSchema.options;

export const POSITIONS = positionSchema.options;

export const MARKET_LABELS = {
  pts: "points",
  reb: "rebounds",
  ast: "assists",
  fg3m: "threes",
  stl: "steals",
  blk: "blocks",
  pra: "PRA",
  pr: "P+R",
  pa: "P+A",
  ra: "R+A",
} as const satisfies Record<MarketId, string>;

export const MARKET_SHORT_LABELS = {
  pts: "PTS",
  reb: "REB",
  ast: "AST",
  fg3m: "3PM",
  stl: "STL",
  blk: "BLK",
  pra: "PRA",
  pr: "P+R",
  pa: "P+A",
  ra: "R+A",
} as const satisfies Record<MarketId, string>;

export const PRIMARY_MARKETS = ["pts", "reb", "ast", "fg3m", "pra"] as const satisfies readonly MarketId[];

export const MORE_MARKETS = ["stl", "blk", "pr", "pa", "ra"] as const satisfies readonly MarketId[];

export const NAV_ITEMS = [
  { href: "/", label: "Today" },
  { href: "/picks/", label: "Picks" },
  { href: "/slip/", label: "Bet Slip" },
  { href: "/method/", label: "Method" },
] as const;
