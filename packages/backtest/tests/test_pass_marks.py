"""The locked pass marks, checked on made-up scores and seasons."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

import numpy as np
import pytest
from backtest.correction import combine_inputs, current_inputs, fit_correction, with_price
from backtest.edge import Estimate, PricedProp, fit_price_model, fit_price_only, gain_over
from backtest.market_agreement import SUMS
from backtest.pass_marks import Score, choose, passes, passes_comparison, score_experiment
from test_correction import TIRED_COST, season

MARKETS = tuple("abcdefghij")


def estimate(errors: float, error: float = 0.01) -> Estimate:
    return Estimate(errors * error, error, 100)


def score(**changed: object) -> Score:
    good = Score(
        name="E1",
        region="all",
        gain=estimate(3),
        clean_gain=estimate(0.1),
        lead=estimate(3),
        bets=estimate(3),
        price_only_bets=estimate(1),
        market_gains=dict.fromkeys(MARKETS, estimate(1)),
        market_bets=dict.fromkeys(MARKETS, estimate(1)),
    )
    return replace(good, **changed)


def positive_in(count: int, of: int = 10) -> dict[str, Estimate | None]:
    return {name: estimate(1 if i < count else -1) for i, name in enumerate(MARKETS[:of])}


def test_a_good_score_passes_every_level() -> None:
    assert passes(score()) == {1, 2, 3}


@pytest.mark.parametrize(
    ("changed", "levels"),
    [
        ({"gain": estimate(2.5)}, set()),
        ({"gain": Estimate(0.0, 0.0, 100)}, set()),
        ({"clean_gain": estimate(0.0)}, set()),
        ({"clean_gain": None}, set()),
        ({"market_gains": positive_in(5)}, set()),
        ({"market_gains": positive_in(6)}, {1, 2, 3}),
        ({"market_gains": positive_in(3, of=7)}, set()),
        ({"market_gains": positive_in(4, of=7)}, {1, 2, 3}),
        ({"lead": estimate(2.5)}, {1, 3}),
        ({"bets": estimate(2.5)}, {1, 2}),
        ({"bets": None}, {1, 2}),
        ({"price_only_bets": estimate(3)}, {1, 2}),
        ({"price_only_bets": None}, {1, 2, 3}),
        ({"market_bets": positive_in(5)}, {1, 2}),
        ({"market_bets": positive_in(5) | dict.fromkeys(MARKETS[5:])}, {1, 2}),
    ],
)
def test_each_condition_is_needed(changed: dict[str, object], levels: set[int]) -> None:
    assert passes(score(**changed)) == levels


def test_the_price_comparison_needs_only_its_return() -> None:
    assert passes_comparison(estimate(2.6), positive_in(6))
    assert not passes_comparison(estimate(2.5), positive_in(6))
    assert not passes_comparison(estimate(2.6), positive_in(5))
    assert not passes_comparison(None, {})


class Fixed:
    """Gives every over the same shift from a fair price."""

    def __init__(self, over: float) -> None:
        self.over = over

    def probability_over(self, props: Sequence[PricedProp]) -> np.ndarray:
        return np.full(len(props), self.over)


def won_overs() -> list[PricedProp]:
    """Overs win everywhere, but on a clean clock they lose."""
    return [
        replace(
            prop,
            clean_injury_clock=index % 4 == 0,
            actual=prop.line + (-1 if index % 4 == 0 else 1),
        )
        for index, prop in enumerate(season(seed=1, props=400))
    ]


def test_the_main_region_decides_which_props_count() -> None:
    props = won_overs()
    models = {"model": Fixed(0.6), "price_only": Fixed(0.5), "current": Fixed(0.55)}
    whole = score_experiment("E1", props=props, region="all", markets=("pts", "stl"), **models)
    clean = score_experiment(
        "E2", props=props, region="clean_injury_clock", markets=("pts", "stl"), **models
    )
    assert whole.gain.value > 0 > clean.gain.value
    assert whole.clean_gain == clean.gain == clean.clean_gain
    assert whole.lead.value > 0 > clean.lead.value
    assert whole.bets.value > 0 > clean.bets.value
    assert set(whole.market_gains) == set(whole.market_bets) == {"pts", "stl"}
    assert all(gain.value > 0 for gain in whole.market_gains.values())
    assert all(gain.value < 0 for gain in clean.market_gains.values())
    assert all(bets.value < 0 for bets in clean.market_bets.values())


def test_the_larger_gain_wins_when_it_leads_by_enough() -> None:
    props = won_overs()
    models = {"E1": Fixed(0.8), "E4": Fixed(0.55), "E5": Fixed(0.9)}
    levels = {"E1": {1, 2}, "E4": {1, 2}, "E5": {1}}
    found = choose(levels, models, {"E1": 43, "E4": 7, "E5": 6}, set(), Fixed(0.5), props)
    assert (found.name, found.second, found.tie) == ("E1", "E4", False)


def test_a_tie_goes_to_fewer_inputs() -> None:
    props = won_overs()
    models = {"E1": Fixed(0.6), "E4": Fixed(0.6)}
    levels = {"E1": {1, 2}, "E4": {1, 2}}
    found = choose(levels, models, {"E1": 43, "E4": 7}, set(), Fixed(0.5), props)
    assert (found.name, found.tie) == ("E4", True)


def test_level_three_comes_before_a_larger_gain() -> None:
    models = {"E1": Fixed(0.9), "E4": Fixed(0.55)}
    levels = {"E1": {1, 2}, "E4": {1, 3}}
    found = choose(levels, models, {"E1": 43, "E4": 7}, set(), Fixed(0.5), won_overs())
    assert (found.name, found.second) == ("E4", None)


def test_an_injury_experiment_is_compared_on_a_clean_clock() -> None:
    models = {"E1": Fixed(0.75), "E2": Fixed(0.55)}
    levels = {"E1": {1, 2}, "E2": {1, 2}}
    inputs = {"E1": 43, "E2": 4}
    assert choose(levels, models, inputs, {"E2"}, Fixed(0.5), won_overs()).name == "E2"
    assert choose(levels, models, inputs, set(), Fixed(0.5), won_overs()).name == "E1"


def test_nothing_wins_below_level_two() -> None:
    levels = {"E1": {1}, "E4": set()}
    models = {"E1": Fixed(0.9), "E4": Fixed(0.8)}
    assert choose(levels, models, {"E1": 43, "E4": 7}, set(), Fixed(0.5), won_overs()) is None


def tired(props, spreads):
    return np.array([[prop.features["is_b2b"]] for prop in props])


def home(props, spreads):
    return np.array([[prop.features["is_home"]] for prop in props])


def test_combined_inputs_hold_the_price_once() -> None:
    props, spreads = season(seed=1, props=3), {"pts": 6.0, "stl": 1.0}
    both = combine_inputs([tired, home], with_current=False)(props, spreads)
    assert (
        both.tolist()
        == np.column_stack([tired(props, spreads), with_price(home)(props, spreads)]).tolist()
    )
    with_e1 = combine_inputs([tired], with_current=True)(props, spreads)
    assert (
        with_e1.tolist()
        == np.column_stack([current_inputs(props, spreads), tired(props, spreads)]).tolist()
    )


def test_a_real_season_is_scored_like_the_measurement_does() -> None:
    from backtest.edge import score_model

    first, second = season(seed=1, tired_cost=TIRED_COST), season(seed=2, tired_cost=TIRED_COST)
    model, price = fit_correction(first), fit_price_only(first)
    current = fit_price_model(first)
    found = score_experiment(
        "E1",
        model=model,
        price_only=price,
        current=current,
        props=second,
        region="all",
        markets=("pts", "stl"),
    )
    expected = score_model(model, price, second)
    assert (found.gain, found.bets, found.price_only_bets) == (
        expected.gain,
        expected.bets,
        expected.price_only_bets,
    )
    assert found.lead == gain_over(model, current, second)


def test_the_lead_is_that_of_the_winner_even_when_it_trails() -> None:
    props = won_overs()
    # Coin flips, so that a small difference is a tie.
    coins = np.random.default_rng(1).choice([-1, 1], len(props))
    props = [replace(p, actual=p.line + int(coin)) for p, coin in zip(props, coins, strict=True)]
    models = {"E1": Fixed(0.51), "E4": Fixed(0.52)}
    levels = {"E1": {1, 2}, "E4": {1, 2}}
    gains = {name: gain_over(model, Fixed(0.5), props).value for name, model in models.items()}
    ahead, behind = sorted(gains, key=gains.get, reverse=True)
    found = choose(levels, models, {ahead: 43, behind: 7}, set(), Fixed(0.5), props)
    assert (found.name, found.second, found.tie) == (behind, ahead, True)
    assert found.lead == gain_over(models[behind], models[ahead], props)
    assert found.lead.value < 0


def test_the_choice_says_which_props_were_compared() -> None:
    models = {"E1": Fixed(0.75), "E2": Fixed(0.55)}
    levels = {"E1": {1, 2}, "E2": {1, 2}}
    inputs = {"E1": 43, "E2": 4}
    clean = choose(levels, models, inputs, {"E2"}, Fixed(0.5), won_overs())
    whole = choose(levels, models, inputs, set(), Fixed(0.5), won_overs())
    assert (clean.region, whole.region) == ("clean_injury_clock", "all")


def test_the_return_covers_only_the_markets_of_the_experiment() -> None:
    # Overs win in pts and lose in stl.
    props = [
        replace(prop, actual=prop.line + (1 if prop.market == "pts" else -1))
        for prop in season(seed=1, props=400)
    ]
    models = {"model": Fixed(0.6), "price_only": Fixed(0.6), "current": Fixed(0.55)}
    found = score_experiment("E6", props=props, region="all", markets=("pts",), **models)
    assert found.bets == found.market_bets["pts"]
    assert found.price_only_bets == found.bets
    assert found.bets.value > 0
    # The gain and the lead still cover every market.
    assert found.gain.n == found.lead.n == len(props)


def test_the_choice_says_which_level_it_passed() -> None:
    models = {"E1": Fixed(0.9), "E4": Fixed(0.55)}
    inputs = {"E1": 43, "E4": 7}
    worth_betting = {"E1": {1, 2}, "E4": {1, 3}}
    better_model = {"E1": {1, 2}, "E4": {1}}
    assert choose(worth_betting, models, inputs, set(), Fixed(0.5), won_overs()).level == 3
    assert choose(better_model, models, inputs, set(), Fixed(0.5), won_overs()).level == 2


def test_markets_that_e6_does_not_move_cannot_change_its_return() -> None:
    untouched = ("stl", "blk", "fg3m")
    names = (*SUMS, *untouched)
    assert len(names) == 10
    props = [
        replace(prop, market=names[index % 10])
        for index, prop in enumerate(season(seed=1, props=2_000, markets=("pts",)))
    ]
    other = [
        replace(prop, actual=2 * prop.line - prop.actual) if prop.market in untouched else prop
        for prop in props
    ]
    models = {"model": Fixed(0.6), "price_only": Fixed(0.58), "current": Fixed(0.55)}

    def scored(name: str, props: list[PricedProp], markets: tuple[str, ...]) -> Score:
        return score_experiment(name, props=props, region="all", markets=markets, **models)

    before, after = (scored("E6", each, tuple(SUMS)) for each in (props, other))
    assert (after.bets, after.price_only_bets) == (before.bets, before.price_only_bets)
    assert after.market_bets == before.market_bets
    assert set(before.market_bets) == set(SUMS)
    assert (after.gain, after.clean_gain, after.lead) != (
        before.gain,
        before.clean_gain,
        before.lead,
    )
    assert before.gain.n == before.lead.n == len(props)
    assert scored("E8", other, names).bets != scored("E8", props, names).bets


@pytest.mark.parametrize(
    ("others", "e2_levels", "name", "level", "region"),
    [
        ({1, 2}, {1, 2}, "E4", 2, "clean_injury_clock"),
        ({1, 2}, {1}, "E1", 2, "all"),
        ({1, 2}, set(), "E1", 2, "all"),
        ({1, 2, 3}, {1, 2}, "E1", 3, "all"),
    ],
)
def test_an_injury_experiment_moves_the_ranking_of_its_own_level_only(
    others: set[int], e2_levels: set[int], name: str, level: int, region: str
) -> None:
    # On a clean clock overs lose, so E4 leads E1 there, and E2 is always last.
    models = {"E1": Fixed(0.75), "E4": Fixed(0.55), "E2": Fixed(0.95)}
    levels = {"E1": others, "E4": others, "E2": e2_levels}
    inputs = {"E1": 43, "E4": 7, "E2": 4}
    found = choose(levels, models, inputs, {"E2"}, Fixed(0.5), won_overs())
    assert (found.name, found.level, found.region) == (name, level, region)
