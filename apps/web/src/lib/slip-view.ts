import { formatEdge, formatLean } from "./derive";
import { MARKET_LABELS } from "./domain";
import { formatLogDate } from "./game-log";
import { eventHref } from "./paths";
import { marketSchema, type MarketId, type Slate } from "./schema";
import type { ShareCard } from "./share-card";
import { readWhenSaved, type SlipChange } from "./slip-changes";
import { sideOf, type SlipItem } from "./slip-types";

export function slipPlayer(item: SlipItem): string {
  return item.player ?? item.label;
}

/** Some older picks saved the market's ID instead of its name. */
function marketOf(item: SlipItem): MarketId | undefined {
  return marketSchema.options.find((id) => id === item.market || MARKET_LABELS[id] === item.market);
}

export function slipText(item: SlipItem): string | null {
  const market = marketOf(item);
  const parts = [item.lean, item.line?.toFixed(1), market ? MARKET_LABELS[market] : item.market];
  return parts.filter(Boolean).join(" ") || null;
}

function isAgainstRead(item: SlipItem): boolean {
  const read = readWhenSaved(item);
  return item.lean !== undefined && read !== null && sideOf(item.lean) !== read;
}

/** Our edge belongs to the side we read, so a pick on the other side has none. */
export function slipEdge(item: SlipItem): string | null {
  return item.edge === undefined || isAgainstRead(item) ? null : formatEdge(item.edge);
}

function changeText(change: SlipChange): string {
  switch (change.kind) {
    case "off-board":
      return "Not on tonight's board";
    case "line-removed":
      return "Line removed";
    case "line-moved":
      return `Line now ${change.line.toFixed(1)}`;
    case "read-flipped":
      return `Read flipped to ${formatLean(change.side)}`;
    case "read-gone":
      return "No read now";
  }
}

export function slipTags(item: SlipItem, changes: readonly SlipChange[]): string[] {
  const readChanged = changes.some(({ kind }) => kind === "read-flipped" || kind === "read-gone");
  return [...changes.map(changeText), ...(isAgainstRead(item) && !readChanged ? ["Against our read"] : [])];
}

export function slipHref(item: SlipItem): string | null {
  if (item.gameId === undefined) {
    return null;
  }
  const market = marketOf(item);
  return eventHref(item.gameId, market && item.player ? { market, player: item.player } : undefined);
}

function nightOf(item: SlipItem, slate: Slate | null): string | undefined {
  return item.dateEt ?? (slate?.games.some(({ game_id }) => game_id === item.gameId) ? slate.date_et : undefined);
}

function shareDate(items: readonly SlipItem[], slate: Slate | null): string | null {
  const nights = items.flatMap((item) => nightOf(item, slate) ?? []).sort();
  const ends = [...new Set([nights.at(0), nights.at(-1)])].filter((night) => night !== undefined);
  return ends.map((night) => formatLogDate(night).toUpperCase()).join(" – ") || null;
}

export function toShareCard(items: readonly SlipItem[], slate: Slate | null): ShareCard {
  return {
    date: shareDate(items, slate),
    picks: items.map((item) => ({ player: slipPlayer(item), text: slipText(item), edge: slipEdge(item) })),
  };
}
