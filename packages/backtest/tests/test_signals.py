"""New terms on top of the price, checked on made-up props."""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pytest
from backtest.edge import fit_price_model, gain_over
from backtest.signals import (
    MISS_GAMES,
    MISS_PULL,
    Scales,
    chance,
    early_gap,
    fit_terms,
    gap,
    known_games,
    lookup,
    past_misses,
    recent_bias,
)
from test_correction import season

START = date(2023, 11, 1)


class Zeros(dict):
    def __missing__(self, key):
        return 0.0


MISSES = Zeros()


def prop(day: int, **changed):
    first = season(seed=1, props=1)[0]
    game = changed.pop("game", day)
    point = changed.pop("point", "1h")
    market = changed.pop("market", "pts")
    return replace(
        first,
        key=(game, changed.pop("player", 101), market, point),
        market=market,
        snapshot_point=point,
        game_date_et=START + timedelta(days=day),
        **changed,
    )


def test_the_gap_alone_is_the_current_model() -> None:
    first, second = season(seed=1), season(seed=2)
    new = fit_terms(first, {"gap": gap}).probability_over(second)
    old = fit_price_model(first).probability_over(second)
    # The spreads differ slightly, because the current model fits them with the gap.
    assert np.abs(new - old).max() < 1e-3


def test_a_term_that_knows_the_result_gets_a_weight_and_a_gain() -> None:
    first, second = season(seed=1, tired_cost=1.0), season(seed=2, tired_cost=1.0)
    terms = {
        "gap": gap,
        "tired": lambda props, scales: np.array([p.features["is_b2b"] for p in props]),
    }
    fitted = fit_terms(first, terms)
    assert fitted.weights["tired"] == pytest.approx(-1.0, abs=0.2)
    assert abs(fitted.weights["gap"]) < 0.2
    lead = gain_over(fitted, fit_price_model(first), second)
    assert lead.value > 3 * lead.error


@pytest.mark.parametrize(("line", "mean"), [(0.5, 0.7), (24.5, 25.0), (3.0, 3.4), (12.0, 9.0)])
def test_the_chance_is_that_of_a_count_with_the_same_mean_and_spread(line, mean) -> None:
    extra = 0.2
    [found] = chance([prop(1, line=line, prediction=mean)], Scales({}, {"pts": extra}))
    rng = np.random.default_rng(0)
    counts = rng.poisson(rng.gamma(1 / extra, mean * extra, 400_000))
    over, under = (counts > line).mean(), (counts < line).mean()
    assert found == pytest.approx(math.log(over / under), abs=0.03)


def test_a_market_without_props_in_the_fit_gets_no_term() -> None:
    fitted = fit_terms(
        season(seed=1, markets=("pts",)),
        {
            "gap": gap,
            "chance": chance,
            "misses": lookup(MISSES, in_spreads=True),
        },
    )
    new = prop(1, market="reb", line=5.5, prediction=9.0, fair_over=0.4)
    MISSES[new.key] = 3.0
    assert fitted.probability_over([new]) == pytest.approx([0.4])


def test_the_size_of_a_term_does_not_change_the_fit() -> None:
    props = season(seed=1, props=400)
    small = fit_terms(props, {"gap": lambda p, s: gap(p, s) / 1000}).probability_over(props)
    assert small == pytest.approx(fit_terms(props, {"gap": gap}).probability_over(props), abs=1e-4)


def test_the_early_gap_is_zero_near_tip() -> None:
    scales = Scales({"pts": 2.0}, {})
    props = [prop(1, point=point, line=20.5, prediction=22.5) for point in ("12h", "6h", "3h")]
    assert early_gap(props, scales).tolist() == [1.0, 1.0, 0.0]


def test_a_stored_value_can_be_read_in_spreads() -> None:
    one = prop(1)
    scales = Scales({"pts": 4.0}, {})
    assert lookup({one.key: 2.0})([one], scales).tolist() == [2.0]
    assert lookup({one.key: 2.0}, in_spreads=True)([one], scales).tolist() == [0.5]


def test_past_misses_use_the_last_line_of_games_that_were_surely_over() -> None:
    props = [
        prop(1, line=20.5, actual=26.5),
        prop(1, point="12h", line=10.5, actual=26.5),
        prop(4, line=20.5, actual=18.5),
        prop(5, line=20.5, actual=40.5),
        prop(6, line=20.5, actual=99.5),
        prop(6, game=60, player=7, line=20.5, actual=0.5),
        prop(6, market="reb", line=5.5, actual=0.5),
    ]
    found = past_misses(list(reversed(props)))
    # Day 5 is only one day before, so it may still be playing 12 hours before tip.
    assert found[(6, 101, "pts", "1h")] == pytest.approx((6 - 2) / (2 + MISS_PULL))
    assert found[(5, 101, "pts", "1h")] == pytest.approx(6 / (1 + MISS_PULL))
    assert found[(1, 101, "pts", "1h")] == 0.0
    assert found[(60, 7, "pts", "1h")] == found[(6, 101, "reb", "1h")] == 0.0


def test_past_misses_forget_games_before_the_last_twenty() -> None:
    old = [prop(day, line=20.5, actual=60.5) for day in range(3)]
    recent = [prop(3 + day, line=20.5, actual=22.5) for day in range(MISS_GAMES)]
    now = prop(40)
    found = past_misses([*old, *recent, now])[now.key]
    assert found == pytest.approx(2 * MISS_GAMES / (MISS_GAMES + MISS_PULL))


def test_known_games_count_the_games_and_not_the_lines() -> None:
    props = [prop(day, point=point) for day in (1, 2, 5, 6) for point in ("12h", "1h")]
    found = known_games(props)
    assert {key[0]: count for key, count in found.items()} == {1: 0, 2: 0, 5: 2, 6: 2}


def test_a_later_result_changes_no_earlier_value() -> None:
    props = season(seed=3, props=1_500, markets=("pts",))
    props = [replace(p, key=(p.key[0], p.key[0] % 9, "pts", p.key[3])) for p in props]
    cut = START + timedelta(days=80)
    changed = [
        replace(p, actual=2 * p.line - p.actual) if p.game_date_et > cut else p for p in props
    ]
    until = {p.key for p in props if p.game_date_et <= cut + timedelta(days=1)}
    for values in (
        past_misses,
        lambda x: recent_bias(x, by_market=True),
        lambda x: recent_bias(x, by_market=False),
    ):
        before, after = values(props), values(changed)
        assert all(before[key] == after[key] for key in until)
        assert any(before[key] != after[key] for key in before)


def test_the_recent_bias_forgets_old_months_and_keeps_markets_apart() -> None:
    def day(number: int, market: str, won: bool, count: int = 500):
        return [
            prop(number, game=1000 * number + i, market=market, fair_over=0.4, line=5.5,
                 actual=9.0 if won else 1.0)
            for i in range(count)
        ]  # fmt: skip

    props = [
        *day(1, "pts", won=True), *day(50, "pts", won=False), *day(50, "reb", won=True),
        *day(51, "pts", won=True), *day(52, "pts", won=True, count=1),
    ]  # fmt: skip
    key = (52_000, 101, "pts", "1h")
    assert recent_bias(props, by_market=True)[key] == pytest.approx(500 * -0.4 / 1000)
    assert recent_bias(props, by_market=False)[key] == pytest.approx(500 * (0.6 - 0.4) / 1500)


def test_each_season_starts_without_a_past() -> None:
    old = prop(1, actual=30.5, line=20.5)
    new = prop(4, season="2024-25")
    assert past_misses([old, new])[new.key] == 0.0
    assert recent_bias([old, new], by_market=True)[new.key] == 0.0
