"""E5: how much the books disagree at the stored line.

A book counts when it prices both sides at that line. DraftKings and FanDuel
take the most bets, so their average is also compared with the other books.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from statistics import fmean, pstdev

import numpy as np
from db.median import VendorQuote

from backtest.edge import PricedProp, fair_shares
from backtest.roi import QuoteKey

DISAGREEMENT_NAMES = ("book_sd", "n_books", "leaders_minus_others")
LEADERS = ("DraftKings", "FanDuel")
MIN_BOOKS = 3
Disagreement = tuple[float, float, float]


def disagreements(
    lines: Mapping[QuoteKey, float], quotes: Mapping[QuoteKey, Sequence[VendorQuote]]
) -> dict[QuoteKey, Disagreement]:
    """Return the SD of the books' P(over), their number, and the leaders' lead.

    The first two are empty below ``MIN_BOOKS`` books. The lead is empty below
    ``MIN_BOOKS`` books besides the leaders, or when neither leader counts.
    """
    return {key: _measure(quotes.get(key, ()), line) for key, line in lines.items()}


def disagreement_inputs(found: Mapping[QuoteKey, Disagreement]):
    """Return the three numbers as inputs."""

    def inputs(props: Sequence[PricedProp], spreads: Mapping[str, float]) -> np.ndarray:
        return np.array([found.get(prop.key, (np.nan,) * 3) for prop in props])

    return inputs


def _measure(quotes: Sequence[VendorQuote], line: float) -> Disagreement:
    shares = dict(fair_shares(quotes, line))
    if len(shares) < MIN_BOOKS:
        return (math.nan,) * 3
    leaders = [shares[name] for name in LEADERS if name in shares]
    others = [share for name, share in shares.items() if name not in LEADERS]
    compared = leaders and len(others) >= MIN_BOOKS
    lead = fmean(leaders) - fmean(others) if compared else math.nan
    return pstdev(shares.values()), float(len(shares)), lead
