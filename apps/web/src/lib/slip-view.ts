import { MARKET_LABELS } from "./domain";
import { formatEdge, roundTenth } from "./derive";
import type { MarketId } from "./schema";
import type { SlipItem } from "./slip-types";

export type SlipSummary = {
  count: number;
  averageAbsoluteEdge: number | null;
  over: number;
  under: number;
};

export type SharePick = {
  player: string;
  detail: string;
  stat: string;
};

const MARKET_IDS = Object.keys(MARKET_LABELS) as MarketId[];

export function displayMarket(market: string): string {
  if (MARKET_IDS.includes(market as MarketId)) {
    return MARKET_LABELS[market as MarketId];
  }
  return market;
}

export function marketIdForSlip(market: string | undefined): MarketId | null {
  if (market === undefined) {
    return null;
  }
  if (MARKET_IDS.includes(market as MarketId)) {
    return market as MarketId;
  }
  const found = MARKET_IDS.find((id) => MARKET_LABELS[id] === market);
  return found ?? null;
}

export function slipPlayer(item: SlipItem): string {
  return item.player ?? item.label;
}

export function slipDetail(item: SlipItem): string {
  const parts: string[] = [];
  if (item.lean) {
    parts.push(item.lean);
  }
  if (typeof item.line === "number") {
    parts.push(`Median line ${item.line.toFixed(1)}`);
  }
  if (item.market) {
    parts.push(displayMarket(item.market));
  }
  if (item.point) {
    parts.push(item.point);
  }
  return parts.join(" · ");
}

export function slipPrediction(item: SlipItem): string | null {
  return typeof item.prediction === "number" ? item.prediction.toFixed(1) : null;
}

export function slipEdge(item: SlipItem): string | null {
  return typeof item.edge === "number" ? formatEdge(item.edge) : null;
}

export function slipSummary(items: readonly SlipItem[]): SlipSummary {
  const edges = items.flatMap((item) =>
    typeof item.edge === "number" && Number.isFinite(item.edge) ? [Math.abs(item.edge)] : [],
  );
  const average = edges.length === 0 ? null : edges.reduce((sum, value) => sum + value, 0) / edges.length;
  return {
    count: items.length,
    averageAbsoluteEdge: average === null ? null : roundTenth(average),
    over: items.filter((item) => item.lean === "Over").length,
    under: items.filter((item) => item.lean === "Under").length,
  };
}

export function slipEventHref(item: SlipItem): string | null {
  if (!item.gameId) {
    return null;
  }
  const params = new URLSearchParams();
  params.set("game", item.gameId);
  const market = marketIdForSlip(item.market);
  if (market) {
    params.set("market", market);
  }
  if (item.player) {
    params.set("player", item.player);
  }
  if (item.point) {
    params.set("point", item.point);
  }
  return `/event/?${params.toString()}`;
}

export function formatShareDate(now: Date): string {
  return new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    weekday: "short",
    month: "short",
    day: "numeric",
  }).format(now);
}

export function sharePicks(items: readonly SlipItem[]): SharePick[] {
  return items.map((item) => {
    const leanLine = [
      item.lean,
      typeof item.line === "number" ? item.line.toFixed(1) : null,
      item.market ? displayMarket(item.market) : null,
    ]
      .filter((part): part is string => typeof part === "string" && part.length > 0)
      .join(" ");
    const detail = item.point ? `${leanLine}${leanLine.length > 0 ? " · " : ""}${item.point}` : leanLine;
    const edge = slipEdge(item);
    const prediction = slipPrediction(item);
    const stat = [edge, prediction]
      .filter((part): part is string => typeof part === "string" && part.length > 0)
      .join(" · ");
    return {
      player: slipPlayer(item),
      detail,
      stat,
    };
  });
}
