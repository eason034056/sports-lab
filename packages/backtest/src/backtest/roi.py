"""Return per unit staked for one combo, at the prices books posted.

A bet is a recommendation with at least one book that posts exactly our line
and prices both sides. It pays the mean payout across those books. A
recommendation with no such book is left out and counted in ``n_unpriced``.
A push returns the stake, so it counts as a bet with zero profit.

``favorite_roi`` stakes the same bets on the side that pays less. When both
sides pay the same, the stake is split between them.

``ci_low`` is a date-clustered bootstrap with the replicates, percentile, and
minimum sample of ``models.metrics``. It is ``None`` below that sample.
"""

from __future__ import annotations

import math
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from statistics import fmean

from db.median import VendorQuote, american_implied_probability
from models.metrics import BOOTSTRAP_PERCENTILE, BOOTSTRAP_REPLICATES, SMALL_SAMPLE

from backtest.gate import label_side
from backtest.rows import ScoredRow

QuoteKey = tuple[int, int, str, str]


@dataclass(frozen=True, slots=True)
class RoiScore:
    """Profit per unit staked for the model and for always taking the favorite."""

    n_bets: int
    n_unpriced: int
    roi: float | None
    ci_low: float | None
    favorite_roi: float | None


@dataclass(frozen=True, slots=True)
class Payout:
    """Profit on a one-unit stake when that side wins."""

    over: float
    under: float

    def profit(self, side: str, *, actual: float, line: float) -> float:
        winner = label_side(actual, line)
        if winner is None:
            return 0.0
        if side != winner:
            return -1.0
        return self.over if side == "over" else self.under

    def favorite_profit(self, *, actual: float, line: float) -> float:
        over = self.profit("over", actual=actual, line=line)
        under = self.profit("under", actual=actual, line=line)
        if self.over == self.under:
            return (over + under) / 2
        return over if self.over < self.under else under


def score_roi(
    rows: Sequence[ScoredRow],
    quotes: Mapping[QuoteKey, Sequence[VendorQuote]],
    *,
    seed: int = 0,
) -> RoiScore:
    """Score the recommendations in ``rows`` against the quotes for each one."""
    n_unpriced = 0
    profits_by_date: dict[object, list[float]] = {}
    favorite_profits: list[float] = []
    for row in rows:
        side = label_side(row.prediction, row.line)
        if side is None:
            continue
        key = (row.game_id, row.player_id, row.market, row.snapshot_point)
        payout = mean_payout(quotes.get(key, ()), row.line)
        if payout is None:
            n_unpriced += 1
            continue
        profit = payout.profit(side, actual=row.actual, line=row.line)
        profits_by_date.setdefault(row.game_date_et, []).append(profit)
        favorite_profits.append(payout.favorite_profit(actual=row.actual, line=row.line))
    profits = [profit for day in profits_by_date.values() for profit in day]
    return RoiScore(
        n_bets=len(profits),
        n_unpriced=n_unpriced,
        roi=fmean(profits) if profits else None,
        ci_low=lower_bound(
            [(sum(day), len(day)) for _, day in sorted(profits_by_date.items())], seed=seed
        ),
        favorite_roi=fmean(favorite_profits) if favorite_profits else None,
    )


def mean_payout(quotes: Sequence[VendorQuote], line: float) -> Payout | None:
    """Average what each side pays across the books that price both sides at ``line``."""
    pairs = _pairs_at_line(quotes, line)
    if not pairs:
        return None
    return Payout(
        over=fmean(over for over, _ in pairs),
        under=fmean(under for _, under in pairs),
    )


def best_payout(quotes: Sequence[VendorQuote], line: float) -> Payout | None:
    """Take the highest payout of each side. The two sides may come from different books."""
    pairs = _pairs_at_line(quotes, line)
    if not pairs:
        return None
    return Payout(
        over=max(over for over, _ in pairs),
        under=max(under for _, under in pairs),
    )


def _pairs_at_line(quotes: Sequence[VendorQuote], line: float) -> list[tuple[float, float]]:
    return [
        (_unit_profit(quote.over_odds), _unit_profit(quote.under_odds))
        for quote in quotes
        if float(quote.line) == line
        and quote.over_odds is not None
        and quote.under_odds is not None
    ]


def _unit_profit(american: int) -> float:
    return float(1 / american_implied_probability(american) - 1)


def lower_bound(days: Sequence[tuple[float, int]], *, seed: int = 0) -> float | None:
    """Return the bootstrap lower bound of the return, resampling whole days.

    Each day is its total profit and its number of bets.
    """
    if len(days) < 2 or sum(count for _, count in days) < SMALL_SAMPLE:
        return None
    rng = random.Random(seed)
    samples: list[float] = []
    for _ in range(BOOTSTRAP_REPLICATES):
        drawn = rng.choices(days, k=len(days))
        samples.append(sum(total for total, _ in drawn) / sum(count for _, count in drawn))
    rank = max(1, math.ceil(BOOTSTRAP_PERCENTILE / 100 * len(samples)))
    return sorted(samples)[rank - 1]
