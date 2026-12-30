"""E4: how far the line and P(over) moved before a decision time.

A move is counted from the decision time just before and from twelve hours
before tip. When that time has no price, the move is empty. An older time does
not take its place, so one input always spans the same hours.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

import numpy as np
from db.constants import SNAPSHOT_POINTS
from db.median import VendorQuote

from backtest.edge import PricedProp, fair_over
from backtest.roi import QuoteKey

MOVE_NAMES = (
    "line_since_previous",
    "log_odds_since_previous",
    "line_since_first",
    "log_odds_since_first",
)
Moves = tuple[float, float, float, float]


def line_moves(
    lines: Mapping[QuoteKey, float], quotes: Mapping[QuoteKey, Sequence[VendorQuote]]
) -> dict[QuoteKey, Moves]:
    """Return the four moves of every line, in the units of the stat and in log-odds."""
    priced = {
        key: (line, _log_odds(fair_over(quotes.get(key, ()), line))) for key, line in lines.items()
    }
    unknown = (math.nan, math.nan)
    moves: dict[QuoteKey, Moves] = {}
    for (game, player, market, point), (line, log_odds) in priced.items():
        position = SNAPSHOT_POINTS.index(point)
        earlier = (SNAPSHOT_POINTS[position - 1], SNAPSHOT_POINTS[0]) if position else ()
        found = [priced.get((game, player, market, name), unknown) for name in earlier]
        previous, first = found or (unknown, unknown)
        moves[(game, player, market, point)] = (
            line - previous[0],
            log_odds - previous[1],
            line - first[0],
            log_odds - first[1],
        )
    return moves


def move_inputs(moves: Mapping[QuoteKey, Moves]):
    """Return the moves as inputs, with the line moves in SDs."""

    def inputs(props: Sequence[PricedProp], spreads: Mapping[str, float]) -> np.ndarray:
        columns = np.array([moves.get(prop.key, (np.nan,) * 4) for prop in props])
        spread = np.array([spreads.get(prop.market, np.inf) for prop in props])
        columns[:, [0, 2]] /= spread[:, None]
        return columns

    return inputs


def _log_odds(probability: float | None) -> float:
    return math.nan if probability is None else math.log(probability / (1 - probability))
