"""Drawn results follow the bookmakers' probability and nothing else."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace

import numpy as np
from backtest.made_up import with_drawn_results
from test_correction import season


def test_the_overs_win_as_often_as_the_price_says() -> None:
    # The books miss the tired players in the real results.
    props = [prop for prop in season(seed=1, tired_cost=2.0) if prop.snapshot_point == "1h"]
    drawn = with_drawn_results(props, seed=1)
    tired = [bool(prop.features["is_b2b"]) for prop in props]
    likely = [prop.fair_over > 0.6 for prop in props]
    for chosen in (tired, [not one for one in tired], likely):
        miss = [
            (prop.winner == "over") - prop.fair_over
            for prop, use in zip(drawn, chosen, strict=True)
            if use
        ]
        assert abs(np.mean(miss)) < 3 * np.std(miss) / len(miss) ** 0.5


def test_only_the_side_of_the_result_changes() -> None:
    props = season(seed=1, props=400)
    drawn = with_drawn_results(props, seed=1)
    moved = 0
    for old, new in zip(props, drawn, strict=True):
        assert replace(new, actual=old.actual) == old
        assert abs(new.actual - new.line) == abs(old.actual - old.line)
        moved += new.actual != old.actual
    assert 0.3 < moved / len(props) < 0.7


def test_one_player_and_game_has_one_draw_per_market_and_any_order_gives_it() -> None:
    props = season(seed=1, props=400)
    drawn = with_drawn_results(props, seed=1)
    winners = defaultdict(set)
    for prop in drawn:
        winners[prop.key[:3]].add(prop.winner)
    assert all(len(found) == 1 for found in winners.values())
    assert with_drawn_results(props[::-1], seed=1)[::-1] == drawn
    assert with_drawn_results(props, seed=2) != drawn


def test_two_markets_of_one_game_are_drawn_apart() -> None:
    first = [replace(p, fair_over=0.5) for p in season(seed=1, markets=("pts",), props=400)]
    second = [replace(p, market="reb", key=(*p.key[:2], "reb", p.key[3])) for p in first]
    a, b = with_drawn_results(first, seed=1), with_drawn_results(second, seed=1)
    same = np.mean([x.winner == y.winner for x, y in zip(a, b, strict=True)])
    assert 0.4 < same < 0.6


def test_a_push_stays_a_push() -> None:
    push = [replace(p, line=20.0, actual=20.0) for p in season(seed=1, props=20)]
    assert with_drawn_results(push, seed=1) == push
