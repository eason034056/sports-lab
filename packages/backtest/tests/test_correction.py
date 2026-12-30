"""How far to move off the bookmakers' probability, checked on made-up seasons."""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from functools import cache

import numpy as np
import pytest
from backtest.correction import fit_correction, with_price
from backtest.edge import PricedProp, fit_price_model, gain_over, price_props, score_holdout
from db.constants import SNAPSHOT_POINTS
from db.median import VendorQuote
from features.contract import FEATURE_NAMES
from rows import labeled_row

LINES = {"pts": 20.5, "stl": 1.5, "blk": 0.5}
MISS = {"pts": 6.0, "stl": 1.0, "blk": 0.8}
HOLD = 1.06
GAME_DAYS = 160
TIRED_COST = 1.0


def american(probability: float) -> int:
    if probability >= 0.5:
        return -round(100 * probability / (1 - probability))
    return round(100 * (1 - probability) / probability)


@cache
def season(
    *,
    seed: int,
    props: int = 4_000,
    markets: tuple[str, ...] = ("pts", "stl"),
    tired_cost: float = 0.0,
    under_bias: float = 0.0,
) -> tuple[PricedProp, ...]:
    """Props priced at four decision times, with one result each.

    The books ignore back-to-back games, which cost ``tired_cost`` in log-odds of
    the over. Every other feature and the model's prediction are noise.
    """
    rng = random.Random(seed)
    rows, predictions, lines, quotes = [], [], {}, {}
    for number in range(props):
        market = markets[number % len(markets)]
        line, miss = LINES[market], MISS[market]
        features = {name: rng.gauss(0.0, 1.0) for name in FEATURE_NAMES}
        features["is_b2b"] = float(rng.random() < 0.25)
        fair = rng.uniform(0.25, 0.75)
        logit = math.log(fair / (1 - fair)) - under_bias - tired_cost * features["is_b2b"]
        over = rng.random() < 1 / (1 + math.exp(-logit))
        prediction = line + rng.gauss(0.0, 0.4) * miss
        for point in SNAPSHOT_POINTS:
            rows.append(
                labeled_row(
                    game_id=number,
                    market=market,
                    snapshot_point=point,
                    game_date_et=date(2023, 11, 1) + timedelta(days=number % GAME_DAYS),
                    actual=line + miss if over else max(0.0, line - miss),
                    features=features,
                )
            )
            predictions.append(prediction)
            key = (number, 101, market, point)
            lines[key] = line
            quotes[key] = [
                VendorQuote(
                    vendor="DraftKings",
                    line=Decimal(str(line)),
                    over_odds=american(fair * HOLD),
                    under_odds=american((1 - fair) * HOLD),
                    bdl_overlap=True,
                )
            ]
    return price_props(rows, predictions, lines, quotes, newly_out={}).props


def test_it_finds_what_the_books_miss_and_the_models_gap_does_not_show() -> None:
    first, second = season(seed=1, tired_cost=TIRED_COST), season(seed=2, tired_cost=TIRED_COST)
    score = score_holdout(first, second, fit=fit_correction)
    assert score.gain.value > 3 * score.gain.error
    assert score.bets.value > 2 * score.bets.error
    lead = gain_over(fit_correction(first), fit_price_model(first), second)
    assert lead.value > 3 * lead.error


def test_it_moves_a_prop_by_as_much_as_the_books_miss() -> None:
    correction = fit_correction(season(seed=1, tired_cost=TIRED_COST))
    second = season(seed=2, tired_cost=TIRED_COST)
    for tired in (True, False):
        chosen = [prop for prop in second if prop.features["is_b2b"] == tired]
        won = np.mean([prop.winner == "over" for prop in chosen])
        assert correction.probability_over(chosen).mean() == pytest.approx(won, abs=0.08)


@pytest.mark.parametrize("seed", [3, 5, 7])
def test_it_stays_on_the_price_when_there_is_nothing_to_find(seed: int) -> None:
    first, second = season(seed=seed), season(seed=seed + 1)
    moved = fit_correction(first).probability_over(second) - fit_price_model(
        first, with_gap=False
    ).probability_over(second)
    assert np.abs(moved).mean() < 0.005


def test_a_bias_in_the_prices_is_used_but_not_credited_to_it() -> None:
    first, second = season(seed=9, under_bias=0.4), season(seed=10, under_bias=0.4)
    score = score_holdout(first, second, fit=fit_correction)
    assert score.gain.value <= 2 * score.gain.error
    expected = fit_correction(first).probability_over(second).mean()
    assert expected == pytest.approx(np.mean([prop.winner == "over" for prop in second]), abs=0.03)


def test_a_market_with_few_props_borrows_from_the_others() -> None:
    thin = season(seed=11, props=100, markets=("blk",), tired_cost=TIRED_COST)
    first = season(seed=12, tired_cost=TIRED_COST) + thin
    score = score_holdout(
        first, season(seed=13, markets=("blk",), tired_cost=TIRED_COST), fit=fit_correction
    )
    assert score.gain.value > 2 * score.gain.error


def test_the_result_of_a_prop_does_not_change_its_own_probability() -> None:
    correction = fit_correction(season(seed=14, tired_cost=TIRED_COST))
    upcoming = season(seed=15, props=200)
    flipped = [replace(prop, actual=2 * prop.line - prop.actual) for prop in upcoming]
    assert list(correction.probability_over(flipped)) == list(correction.probability_over(upcoming))


def test_a_push_teaches_nothing() -> None:
    props = season(seed=16, props=1_000, tired_cost=TIRED_COST)
    pushes = tuple(replace(prop, actual=prop.line) for prop in season(seed=17, props=200))
    upcoming = season(seed=18, props=200)
    assert list(fit_correction(props + pushes).probability_over(upcoming)) == list(
        fit_correction(props).probability_over(upcoming)
    )


def test_a_few_nights_are_too_few_to_learn_from() -> None:
    props = [
        replace(prop, game_date_et=date(2023, 11, 1 + index % 4))
        for index, prop in enumerate(season(seed=20, props=1_000, tired_cost=TIRED_COST))
    ]
    assert fit_correction(props).n_trees == 0


def only(name: str) -> Callable[[Sequence[PricedProp], Mapping[str, float]], np.ndarray]:
    return with_price(lambda props, spreads: np.array([[prop.features[name]] for prop in props]))


def test_it_learns_only_from_the_inputs_it_is_given() -> None:
    first, second = season(seed=1, tired_cost=TIRED_COST), season(seed=2, tired_cost=TIRED_COST)
    told = fit_correction(first, inputs=only("is_b2b"))
    score = score_holdout(first, second, fit=lambda props: told)
    assert score.gain.value > 3 * score.gain.error
    assert fit_correction(first, inputs=only("is_home")).n_trees == 0


def test_new_inputs_come_with_the_line_the_price_and_the_hours_but_no_prediction() -> None:
    (prop,) = season(seed=1, props=1)[:1]
    spreads = {prop.market: 4.0}
    columns = only("is_b2b")([prop, replace(prop, prediction=99.0)], spreads)
    price = math.log(prop.fair_over / (1 - prop.fair_over))
    expected = [prop.features["is_b2b"], prop.line / 4.0, price, 12.0]
    assert columns.tolist() == [pytest.approx(expected)] * 2


def test_an_empty_input_is_allowed() -> None:
    def half_empty(props: Sequence[PricedProp], spreads: Mapping[str, float]) -> np.ndarray:
        return np.array(
            [[prop.features["is_b2b"] if prop.market == "pts" else np.nan] for prop in props]
        )

    first, second = season(seed=1, tired_cost=TIRED_COST), season(seed=2, tired_cost=TIRED_COST)
    correction = fit_correction(first, inputs=with_price(half_empty))
    assert correction.n_trees > 0
    assert np.isfinite(correction.probability_over(second)).all()


def test_an_input_that_was_never_empty_in_the_fit_cannot_be_empty_later() -> None:
    def tired(props: Sequence[PricedProp], spreads: Mapping[str, float]) -> np.ndarray:
        return np.array([[prop.features["is_b2b"]] for prop in props])

    first = season(seed=1, tired_cost=TIRED_COST)
    unknown = dict(first[0].features) | {"is_b2b": math.nan}
    later = [replace(first[0], features=unknown)]
    for fitted_on in (first, season(seed=3)):
        with pytest.raises(ValueError, match=r"never empty in the fit: \[0\]"):
            fit_correction(fitted_on, inputs=with_price(tired)).probability_over(later)


def test_a_prop_names_its_game_and_player() -> None:
    assert season(seed=1, props=2)[4].key == (1, 101, "stl", "12h")


def test_too_few_props_give_no_correction() -> None:
    assert fit_correction(season(seed=19, props=50)) is None
