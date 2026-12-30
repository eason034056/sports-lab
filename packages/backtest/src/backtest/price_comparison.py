"""E7: bet on the one book whose price is behind the others. No player model.

The other books give P(over) at the stored line. Three numbers per market turn
it into P(over) at the line of one book: an intercept, a slope, and the value
of one SD of line difference. Fit and bet one market at a time.
"""

from __future__ import annotations

import math
from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from statistics import pstdev

import numpy as np
from db.median import VendorQuote, american_implied_probability
from models.contract import LabeledRow

from backtest.edge import MIN_PROPS, fair_shares, fit_logistic, prop_key, sigmoid
from backtest.roi import Payout, QuoteKey

MIN_OTHERS = 3
MAX_SHIFT = 0.5


@dataclass(frozen=True, slots=True)
class Offers:
    """Every price that may be bet on, one entry per quote.

    ``prop`` numbers the player, market, and decision time. ``others`` is the
    log-odds of the over at the other books. ``shift`` is the stored line minus
    this book's line, in SDs. ``weight`` gives each prop a total of one.
    """

    prop: np.ndarray
    date: tuple[Hashable, ...]
    others: np.ndarray
    shift: np.ndarray
    line: np.ndarray
    actual: np.ndarray
    over: np.ndarray
    under: np.ndarray
    weight: np.ndarray


@dataclass(frozen=True, slots=True)
class PriceComparison:
    """The three learned numbers of one market."""

    intercept: float
    slope: float
    line_value: float

    def probability_over(self, offers: Offers) -> np.ndarray:
        added = self.intercept + self.slope * offers.others + self.line_value * offers.shift
        return sigmoid(offers.others + added)


def result_spread(rows: Sequence[LabeledRow], lines: Mapping[QuoteKey, float]) -> float:
    """Return the SD of the result minus the line."""
    return pstdev(row.actual - lines[prop_key(row)] for row in rows if prop_key(row) in lines)


def book_offers(
    rows: Sequence[LabeledRow],
    lines: Mapping[QuoteKey, float],
    quotes: Mapping[QuoteKey, Sequence[VendorQuote]],
    *,
    spread: float,
) -> Offers:
    """Return the prices of ``rows`` that may be bet on.

    A quote needs both sides, a margin of zero or more, a line within
    ``MAX_SHIFT`` SDs of the stored line, and ``MIN_OTHERS`` other books that
    price both sides at the stored line.
    """
    dates: list[Hashable] = []
    found: list[tuple[float, ...]] = []
    for row in rows:
        line = lines.get(prop_key(row))
        if line is None:
            continue
        sound = [quote for quote in quotes.get(prop_key(row), ()) if _is_sound(quote)]
        shares = dict(fair_shares(sound, line))
        total = sum(shares.values())
        kept = []
        for quote in sound:
            shift = (line - float(quote.line)) / spread
            n_others = len(shares) - (quote.vendor in shares)
            if abs(shift) > MAX_SHIFT or n_others < MIN_OTHERS:
                continue
            fair = (total - shares.get(quote.vendor, 0.0)) / n_others
            kept.append(
                (
                    math.log(fair / (1 - fair)),
                    shift,
                    float(quote.line),
                    row.actual,
                    _payout(quote.over_odds),
                    _payout(quote.under_odds),
                )
            )
        found.extend((len(dates), *offer, 1 / len(kept)) for offer in kept)
        dates.append(row.game_date_et)
    columns = np.array(found, float).reshape(-1, 8).T
    prop = columns[0].astype(int)
    return Offers(prop, tuple(dates), *columns[1:])


def fit_price_comparison(offers: Offers) -> PriceComparison | None:
    """Learn the three numbers. ``None`` below ``MIN_PROPS`` props. A push teaches nothing."""
    decided = offers.actual != offers.line
    prop = offers.prop[decided]
    if len(np.unique(prop)) < MIN_PROPS:
        return None
    others = offers.others[decided]
    positions: dict[Hashable, int] = {}
    day = np.array([positions.setdefault(date, len(positions)) for date in offers.date])
    terms, _ = fit_logistic(
        np.column_stack([np.ones(len(others)), others, offers.shift[decided]]),
        (offers.actual > offers.line)[decided].astype(float),
        others,
        # A weak pull toward the other books' price.
        np.ones(3),
        day[prop],
        offers.weight[decided],
    )
    return PriceComparison(*terms.tolist())


def best_bets(model: PriceComparison, offers: Offers) -> list[tuple[Hashable, float]]:
    """Return the date and profit of each bet: per prop, the best return above zero."""
    over = model.probability_over(offers)
    if_over = over * (1 + offers.over) - 1
    if_under = (1 - over) * (1 + offers.under) - 1
    expected = np.maximum(if_over, if_under)
    bets: list[tuple[Hashable, float]] = []
    settled: set[int] = set()
    for index in np.lexsort((-expected, offers.prop)).tolist():
        prop = int(offers.prop[index])
        if prop in settled:
            continue
        settled.add(prop)
        if expected[index] <= 0:
            continue
        side = "over" if if_over[index] >= if_under[index] else "under"
        payout = Payout(float(offers.over[index]), float(offers.under[index]))
        profit = payout.profit(
            side, actual=float(offers.actual[index]), line=float(offers.line[index])
        )
        bets.append((offers.date[prop], profit))
    return bets


def _is_sound(quote: VendorQuote) -> bool:
    if quote.over_odds is None or quote.under_odds is None:
        return False
    return _adds_up(quote.over_odds, quote.under_odds)


@cache
def _adds_up(over_odds: int, under_odds: int) -> bool:
    return american_implied_probability(over_odds) + american_implied_probability(under_odds) >= 1


@cache
def _payout(american: int) -> float:
    return float(1 / american_implied_probability(american) - 1)
