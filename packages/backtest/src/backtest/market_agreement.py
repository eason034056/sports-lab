"""E6: how far a line is from what the player's other lines add up to.

Medians do not add up exactly, so each sum first loses its own average
difference in the season that is fitted on. ``stl``, ``blk``, and ``fg3m`` are
in no sum. Fit with ``markets=SUMS`` to leave them on the price.
"""

from __future__ import annotations

from collections.abc import Collection, Iterator, Mapping, Sequence
from statistics import fmean
from types import MappingProxyType

import numpy as np

from backtest.edge import PricedProp
from backtest.roi import QuoteKey

AGREEMENT_NAMES = ("other_lines_minus_line",)
# Each sum adds the markets of its first part and subtracts those of its second.
SUMS: Mapping[str, tuple[tuple[tuple[str, ...], tuple[str, ...]], ...]] = MappingProxyType(
    {
        "pts": ((("pr",), ("reb",)), (("pa",), ("ast",)), (("pra",), ("ra",))),
        "reb": ((("pr",), ("pts",)), (("ra",), ("ast",)), (("pra",), ("pa",))),
        "ast": ((("pa",), ("pts",)), (("ra",), ("reb",)), (("pra",), ("pr",))),
        "pr": ((("pts", "reb"), ()), (("pra",), ("ast",))),
        "pa": ((("pts", "ast"), ()), (("pra",), ("reb",))),
        "ra": ((("reb", "ast"), ()), (("pra",), ("pts",))),
        "pra": (
            (("pts", "reb", "ast"), ()),
            (("pr", "ast"), ()),
            (("pa", "reb"), ()),
            (("ra", "pts"), ()),
        ),
    }
)


def market_gaps(
    lines: Mapping[QuoteKey, float], *, usual_from: Collection[int]
) -> dict[QuoteKey, float]:
    """Return what each line should be minus the line, in the units of the stat.

    ``lines`` holds every market. The games in ``usual_from`` teach the usual
    difference of each sum. A line without a usable sum is left out.
    """
    taught: dict[tuple[str, int], list[float]] = {}
    for key, line in lines.items():
        if key[0] in usual_from:
            for number, total in _totals(lines, key):
                taught.setdefault((key[2], number), []).append(total - line)
    usual = {which: fmean(differences) for which, differences in taught.items()}
    gaps: dict[QuoteKey, float] = {}
    for key, line in lines.items():
        found = [
            total - line - usual[key[2], number]
            for number, total in _totals(lines, key)
            if (key[2], number) in usual
        ]
        if found:
            gaps[key] = fmean(found)
    return gaps


def agreement_inputs(gaps: Mapping[QuoteKey, float]):
    """Return the gap in SDs as one input, empty where there is none."""

    def inputs(props: Sequence[PricedProp], spreads: Mapping[str, float]) -> np.ndarray:
        return np.array(
            [[gaps.get(prop.key, np.nan) / spreads.get(prop.market, np.inf)] for prop in props]
        )

    return inputs


def _totals(lines: Mapping[QuoteKey, float], key: QuoteKey) -> Iterator[tuple[int, float]]:
    game, player, market, point = key
    for number, (added, taken) in enumerate(SUMS.get(market, ())):
        parts = [lines.get((game, player, name, point)) for name in (*added, *taken)]
        if None not in parts:
            yield number, sum(parts[: len(added)]) - sum(parts[len(added) :])
