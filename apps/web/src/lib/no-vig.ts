import type { BookQuote } from "./schema";

export type MarketPrice = { over: number; books: number };

export function impliedProbability(american: number | null): number | null {
  if (american === null || !Number.isFinite(american) || Math.abs(american) < 100) {
    return null;
  }
  return american < 0 ? -american / (-american + 100) : 100 / (american + 100);
}

/** How far a book's two implied probabilities add up past one. */
export function bookMargin(quote: Pick<BookQuote, "over_odds" | "under_odds">): number | null {
  const over = impliedProbability(quote.over_odds);
  const under = impliedProbability(quote.under_odds);
  return over === null || under === null ? null : over + under - 1;
}

/** The over's share of the two implied probabilities, which removes the book's margin. */
export function noVigOver(quote: Pick<BookQuote, "over_odds" | "under_odds">): number | null {
  const over = impliedProbability(quote.over_odds);
  const under = impliedProbability(quote.under_odds);
  if (over === null || under === null) {
    return null;
  }
  return over / (over + under);
}

/**
 * Average the no-vig over price across books that post exactly `medianLine`.
 *
 * An over at 24.5 and an over at 26.5 are different bets, so other lines
 * cannot join the average.
 */
export function marketPrice(books: readonly BookQuote[], medianLine: number): MarketPrice | null {
  const prices = books
    .filter((quote) => quote.line === medianLine)
    .map(noVigOver)
    .filter((price): price is number => price !== null);
  if (prices.length === 0) {
    return null;
  }
  return { over: prices.reduce((sum, price) => sum + price, 0) / prices.length, books: prices.length };
}
