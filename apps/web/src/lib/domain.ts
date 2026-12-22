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

export const NAV_ITEMS = [
  { href: "/", label: "Today" },
  { href: "/picks/", label: "Picks" },
  { href: "/slip/", label: "Bet Slip" },
  { href: "/method/", label: "Method" },
] as const;
