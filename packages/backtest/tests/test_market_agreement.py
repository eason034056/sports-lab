"""How far a line is from what the player's other lines add up to."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest
from backtest.correction import fit_correction, with_price
from backtest.edge import fit_price_only, gain_over
from backtest.market_agreement import SUMS, agreement_inputs, market_gaps
from backtest.roi import QuoteKey
from test_correction import TIRED_COST, only, season

ADDS_UP = {"pts": 20.0, "reb": 8.0, "ast": 5.0, "pr": 28.0, "pa": 25.0, "ra": 13.0, "pra": 33.0}


def slate(game: int, point: str = "6h", **changed: float | None) -> dict[QuoteKey, float]:
    lines = ADDS_UP | changed
    return {(game, 101, name, point): line for name, line in lines.items() if line is not None}


def test_every_sum_holds_when_the_lines_add_up() -> None:
    assert set(SUMS) == set(ADDS_UP)
    assert [len(SUMS[name]) for name in ("pts", "reb", "ast", "pr", "pa", "ra", "pra")] == [
        3, 3, 3, 2, 2, 2, 4,
    ]  # fmt: skip
    gaps = market_gaps(slate(1) | slate(2), usual_from={1})
    assert len(gaps) == 14
    assert list(gaps.values()) == pytest.approx([0.0] * 14)


def test_each_market_equals_its_sums() -> None:
    for market, sums in SUMS.items():
        for added, taken in sums:
            total = sum(ADDS_UP[name] for name in added) - sum(ADDS_UP[name] for name in taken)
            assert total == ADDS_UP[market]


def test_the_gap_is_what_the_line_should_be_minus_the_line() -> None:
    gaps = market_gaps(slate(1) | slate(2, pra=30.0), usual_from={1})
    assert gaps[(2, 101, "pra", "6h")] == pytest.approx(3.0)
    assert gaps[(2, 101, "pts", "6h")] == pytest.approx((0 + 0 - 3) / 3)
    assert gaps[(2, 101, "pr", "6h")] == pytest.approx(-3 / 2)


def test_each_sum_loses_its_own_usual_difference_before_the_average() -> None:
    usual = slate(1, reb=None, ast=None, ra=None, pts=None) | slate(1, "3h", pr=31.0, pa=None)
    # In game 1 pra is 33 and pr + ast is known only at 3h, where it is 36.
    gaps = market_gaps(usual | slate(2, pr=31.0, pa=None, ra=None, pts=None), usual_from={1})
    assert gaps[(2, 101, "pra", "6h")] == pytest.approx(0.0)


def test_only_the_named_games_teach_the_usual_difference() -> None:
    first = market_gaps(slate(1) | slate(2, pra=30.0), usual_from={1})
    later = market_gaps(slate(1) | slate(2, pra=30.0) | slate(3, pra=50.0), usual_from={1})
    assert {key: later[key] for key in first} == first


def test_other_players_games_and_times_do_not_help() -> None:
    lines = slate(1) | {
        (2, 101, "pra", "6h"): 33.0,
        (2, 102, "pr", "6h"): 28.0,
        (3, 101, "ast", "6h"): 5.0,
        (2, 101, "ast", "3h"): 5.0,
    }
    assert all(key[0] == 1 for key in market_gaps(lines, usual_from={1}))


def test_single_markets_without_a_sum_get_no_gap() -> None:
    lines = slate(1) | {(1, 101, name, "6h"): 1.5 for name in ("stl", "blk", "fg3m")}
    assert {key[2] for key in market_gaps(lines, usual_from={1})} == set(SUMS)


def test_the_input_is_counted_in_sds_and_can_be_empty() -> None:
    prop = season(seed=1, props=1)[0]
    other = replace(prop, key=(99, 101, "pts", "12h"))
    columns = agreement_inputs({prop.key: 2.0})([prop, other], {"pts": 4.0})
    assert columns[0].tolist() == [0.5]
    assert np.isnan(columns[1]).all()


def test_a_market_left_out_keeps_the_price_and_teaches_nothing() -> None:
    first, second = season(seed=1, tired_cost=TIRED_COST), season(seed=2, tired_cost=TIRED_COST)
    inputs = only("is_b2b")
    fitted = fit_correction(first, inputs=inputs, markets=("pts",))
    assert fitted.n_trees > 0
    gain = gain_over(fitted, fit_price_only(first), second)
    assert gain.value > 3 * gain.error
    price = fit_price_only(first).probability_over(second)
    moved = fitted.probability_over(second) != price
    assert [prop.market for prop, m in zip(second, moved, strict=True) if m].count("stl") == 0
    assert moved.any()
    reversed_steals = [
        replace(prop, actual=2 * prop.line - prop.actual) if prop.market == "stl" else prop
        for prop in first
    ]
    again = fit_correction(reversed_steals, inputs=inputs, markets=("pts",))
    points = [prop for prop in second if prop.market == "pts"]
    assert list(again.probability_over(points)) == pytest.approx(
        list(fitted.probability_over(points)), rel=1e-12
    )


def test_an_input_may_be_empty_in_a_market_that_is_left_out() -> None:
    def points_only(props, spreads):
        return np.array(
            [[prop.features["is_b2b"] if prop.market == "pts" else np.nan] for prop in props]
        )

    fitted = fit_correction(
        season(seed=1, tired_cost=TIRED_COST), inputs=with_price(points_only), markets=("pts",)
    )
    assert np.isfinite(fitted.probability_over(season(seed=2, tired_cost=TIRED_COST))).all()
