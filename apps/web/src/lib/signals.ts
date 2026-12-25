import { formatEdge, formatLean, lastTenForSide, roundTenth, type Side, type SideRecord } from "./derive";
import { summarizeGames, type LoggedGame } from "./game-log";
import { marketPrice } from "./no-vig";
import type { BookQuote, MarketId, Prop } from "./schema";

export type Verdict = "supports" | "against" | "neutral" | "unknown" | "our-read";

export type Signal = {
  id: "market" | "last10" | "season" | "projection";
  label: string;
  detail: string;
  value: string;
  /** The whole percent behind the bar, or null when the row has none. */
  share: number | null;
  verdict: Verdict;
};

export type SignalInput = {
  side: Side;
  prop: Pick<Prop, "market" | "prediction" | "l10_hits" | "l10_n" | "l10_pushes"> & { line: number };
  books: readonly BookQuote[];
  season: readonly LoggedGame[];
};

type Thresholds = { supports: number; against: number };

const MARKET_THRESHOLDS: Thresholds = { supports: 52, against: 48 };
const LAST_TEN_THRESHOLDS: Thresholds = { supports: 60, against: 40 };
const SEASON_THRESHOLDS: Thresholds = { supports: 55, against: 45 };

const NO_DATA = { value: "—", share: null, verdict: "unknown" } as const;

function judge(percent: number, thresholds: Thresholds): Verdict {
  if (percent >= thresholds.supports) {
    return "supports";
  }
  return percent <= thresholds.against ? "against" : "neutral";
}

function wholePercent(share: number): number {
  return Math.round(share * 100);
}

export function seasonForSide(
  games: readonly LoggedGame[],
  market: MarketId,
  line: number,
  side: Side,
): (SideRecord & { average: number }) | null {
  const summary = summarizeGames(
    games.filter((game) => game.minutes > 0),
    market,
    line,
  );
  if (summary.average === null) {
    return null;
  }
  return { hits: side === "over" ? summary.overs : summary.unders, n: summary.count, average: summary.average };
}

function marketSignal({ side, prop, books }: SignalInput): Signal {
  const row = { id: "market", label: "Market price" } as const;
  const price = marketPrice(books, prop.line);
  if (price === null) {
    return { ...row, ...NO_DATA, detail: `No book prices both sides at ${prop.line.toFixed(1)}` };
  }
  const percent = wholePercent(side === "over" ? price.over : 1 - price.over);
  return {
    ...row,
    detail: `No-vig ${side} price, ${price.books} ${price.books === 1 ? "book" : "books"}`,
    value: `${percent}%`,
    share: percent,
    verdict: judge(percent, MARKET_THRESHOLDS),
  };
}

function lastTenSignal({ side, prop }: SignalInput): Signal {
  const row = { id: "last10", label: "Last 10 games" } as const;
  const record = lastTenForSide(prop, side);
  if (record === null) {
    return { ...row, ...NO_DATA, detail: "No record at this line yet" };
  }
  const share = (record.hits / record.n) * 100;
  return {
    ...row,
    detail: `${formatLean(side)} ${prop.line.toFixed(1)} in ${record.hits} of ${record.n}`,
    value: `${record.hits}/${record.n}`,
    share: Math.round(share),
    verdict: judge(share, LAST_TEN_THRESHOLDS),
  };
}

function seasonSignal({ side, prop, season }: SignalInput): Signal {
  const row = { id: "season", label: "Season hit rate" } as const;
  const record = seasonForSide(season, prop.market, prop.line, side);
  if (record === null) {
    return { ...row, ...NO_DATA, detail: "No games logged this season" };
  }
  const percent = wholePercent(record.hits / record.n);
  return {
    ...row,
    detail: `Season avg ${record.average.toFixed(1)} vs line ${prop.line.toFixed(1)}`,
    value: `${percent}%`,
    share: percent,
    verdict: judge(percent, SEASON_THRESHOLDS),
  };
}

function projectionSignal({ prop }: SignalInput): Signal {
  return {
    id: "projection",
    label: "Projection",
    detail: `${formatEdge(roundTenth(prop.prediction - prop.line))} vs line ${prop.line.toFixed(1)}`,
    value: prop.prediction.toFixed(1),
    share: null,
    verdict: "our-read",
  };
}

/**
 * The four rows behind a read, always in the same order.
 *
 * The side comes from the projection, so the projection always agrees with it.
 * Its row is shown as our read and is never judged.
 */
export function readSignals(input: SignalInput): Signal[] {
  return [marketSignal(input), lastTenSignal(input), seasonSignal(input), projectionSignal(input)];
}

export function formatAgreement(signals: readonly Signal[]): string | null {
  const judged = signals.filter((signal) => signal.verdict !== "our-read" && signal.verdict !== "unknown");
  if (judged.length === 0) {
    return null;
  }
  const agree = judged.filter((signal) => signal.verdict === "supports").length;
  return `${agree} of ${judged.length} other ${judged.length === 1 ? "signal agrees" : "signals agree"}`;
}
