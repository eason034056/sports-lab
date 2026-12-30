"""Draw results in which the bookmakers are right, to test a recipe on them."""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import replace

from backtest.edge import PricedProp


def with_drawn_results(props: Sequence[PricedProp], *, seed: int) -> list[PricedProp]:
    """Return the props with a winner drawn from the bookmakers' probability.

    Every line of one player, game, and market shares one draw. When the drawn
    side is not the real one, the result moves to the other side of the line at
    the same distance. A result equal to the line stays.
    """
    changed = []
    for prop in props:
        game, player, market, _ = prop.key
        # The seed names the prop, so the order of the props does not matter.
        draw = random.Random(f"{seed}:{game}:{player}:{market}").random()
        winner = "over" if draw < prop.fair_over else "under"
        moved = prop.winner is not None and prop.winner != winner
        changed.append(replace(prop, actual=2 * prop.line - prop.actual) if moved else prop)
    return changed
