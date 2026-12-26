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

type JudgedSignal = { label: string; supports: number; against: number };

/** The percents at which each signal supports our read or goes against it. Between them it is neutral. */
export const JUDGED_SIGNALS = {
  market: { label: "Market price", supports: 52, against: 48 },
  last10: { label: "Last 10 games", supports: 60, against: 40 },
  season: { label: "Season hit rate", supports: 55, against: 45 },
} as const satisfies Partial<Record<Signal["id"], JudgedSignal>>;

const NO_DATA = { value: "—", share: null, verdict: "unknown" } as const;

function judge(percent: number, { supports, against }: JudgedSignal): Verdict {
  if (percent >= supports) {
    return "supports";
  }
  return percent <= against ? "against" : "neutral";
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
  const row = { id: "market", label: JUDGED_SIGNALS.market.label } as const;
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
    verdict: judge(percent, JUDGED_SIGNALS.market),
  };
}

function lastTenSignal({ side, prop }: SignalInput): Signal {
  const row = { id: "last10", label: JUDGED_SIGNALS.last10.label } as const;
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
    verdict: judge(share, JUDGED_SIGNALS.last10),
  };
}

function seasonSignal({ side, prop, season }: SignalInput): Signal {
  const row = { id: "season", label: JUDGED_SIGNALS.season.label } as const;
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
    verdict: judge(percent, JUDGED_SIGNALS.season),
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
