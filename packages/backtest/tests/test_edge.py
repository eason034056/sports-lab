"""What the model adds to the price, checked on made-up props with a known answer."""

from __future__ import annotations

import math
import random
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from backtest.edge import (
    NEW_ABSENCE_MINUTES,
    REGIONS,
    PricedProp,
    clustered_mean,
    fit_price_model,
    lead_over,
    newly_out_minutes,
    price_props,
    score_holdout,
    side_returns,
)
from backtest.roi import Payout, best_payout, mean_payout
from db.median import VendorQuote
from models.contract import LabeledRow
from rows import labeled_row, zero_features

LINE = 20.5
MISS = 5.0
START = date(2023, 11, 1)


def quote(over: int | None, under: int | None, *, vendor: str, line: float = LINE) -> VendorQuote:
    return VendorQuote(
        vendor=vendor,
        line=Decimal(str(line)),
        over_odds=over,
        under_odds=under,
        bdl_overlap=True,
    )


def prop(
    *,
    pick: str = "over",
    winner: str = "over",
    day: int = 0,
    market: str = "pts",
    fair_over: float = 0.5,
    payout: Payout | None = None,
    best: Payout | None = None,
    gap: float = 1.0,
    snapshot_point: str = "12h",
    clean_injury_clock: bool = True,
    new_minutes_out: float = 0.0,
) -> PricedProp:
    paid = payout or Payout(over=0.9, under=0.9)
    actual = {"over": LINE + MISS, "under": LINE - MISS, "push": LINE}[winner]
    return PricedProp(
        key=(day, 101, market, snapshot_point),
        market=market,
        snapshot_point=snapshot_point,
        season="2023-24",
        game_date_et=START + timedelta(days=day),
        line=LINE,
        actual=actual,
        prediction=LINE + (gap if pick == "over" else -gap),
        fair_over=fair_over,
        mean=paid,
        best=best or paid,
        clean_injury_clock=clean_injury_clock,
        new_minutes_out=new_minutes_out,
        features=zero_features(),
    )


def simulated(
    n: int, *, weight: float, under_bias: float = 0.0, seed: int, hold: float = 0.06
) -> list[PricedProp]:
    """Props with true log-odds of the price, less a bias, plus ``weight`` per SD of gap."""
    rng = random.Random(seed)
    props: list[PricedProp] = []
    for index in range(n):
        fair = rng.uniform(0.35, 0.65)
        gap = rng.gauss(0.0, 0.4)
        logit = math.log(fair / (1 - fair)) - under_bias + weight * gap
        over = rng.random() < 1 / (1 + math.exp(-logit))
        payout = Payout(over=1 / (fair * (1 + hold)) - 1, under=1 / ((1 - fair) * (1 + hold)) - 1)
        props.append(
            prop(
                pick="over" if gap > 0 else "under",
                gap=abs(gap) * MISS,
                winner="over" if over else "under",
                day=index % 160,
                market=("pts", "stl")[index % 2],
                fair_over=fair,
                payout=payout,
            )
        )
    return props


def test_the_best_price_comes_from_a_different_book_for_each_side() -> None:
    quotes = [
        quote(100, -120, vendor="DraftKings"),
        quote(-125, 110, vendor="FanDuel"),
        quote(300, 300, vendor="Caesars", line=LINE + 1),
        quote(400, None, vendor="BetMGM"),
    ]
    best = best_payout(quotes, LINE)
    assert (best.over, best.under) == (pytest.approx(1.0), pytest.approx(1.1))
    mean = mean_payout(quotes, LINE)
    assert mean.over == pytest.approx((1.0 + 0.8) / 2)
    assert best_payout(quotes, LINE + 2) is None


def test_the_error_grows_when_results_move_together_within_a_date() -> None:
    spread_out = [(day, 1.0 if (day + n) % 2 else -1.0) for day in range(20) for n in range(10)]
    together = [(day, 1.0 if day % 2 else -1.0) for day in range(20) for _ in range(10)]
    assert clustered_mean(spread_out).value == clustered_mean(together).value == 0.0
    assert clustered_mean(spread_out).error == pytest.approx(0.0)
    assert clustered_mean(together).error == pytest.approx(1 / math.sqrt(19))
    assert clustered_mean(together).n == 200


@pytest.mark.parametrize("pairs", [[], [(1, 0.5), (1, -0.5)]], ids=["nothing", "one date"])
def test_one_date_is_not_enough_for_an_error(pairs: list[tuple[int, float]]) -> None:
    assert clustered_mean(pairs) is None


def test_every_way_of_betting_is_scored_on_the_same_props() -> None:
    cheap_over = Payout(over=0.5, under=1.5)
    props = [
        prop(pick="over", winner="over", day=0, payout=cheap_over),
        prop(pick="under", winner="over", day=1, payout=cheap_over),
        prop(pick="under", winner="under", day=2, payout=cheap_over),
        prop(pick="over", winner="push", day=3, payout=cheap_over),
    ]
    returns = side_returns(props, price="mean")
    assert {name: score.value for name, score in returns.items()} == {
        "model": pytest.approx((0.5 - 1 + 1.5 + 0) / 4),
        "over": pytest.approx((0.5 + 0.5 - 1 + 0) / 4),
        "under": pytest.approx((-1 - 1 + 1.5 + 0) / 4),
        "favorite": pytest.approx((0.5 + 0.5 - 1 + 0) / 4),
    }


def test_the_best_price_pays_the_model_more_than_the_mean_price() -> None:
    better = Payout(over=1.0, under=1.0)
    props = [prop(day=day, best=better) for day in range(4)]
    assert side_returns(props, price="mean")["model"].value == pytest.approx(0.9)
    assert side_returns(props, price="best")["model"].value == pytest.approx(1.0)


def test_a_model_that_only_leans_under_has_no_lead_over_always_under() -> None:
    props = [
        prop(pick="under", winner="under" if day % 5 else "over", day=day, fair_over=0.6)
        for day in range(50)
    ]
    assert lead_over(props, "over", price="mean").value > 0.5
    assert lead_over(props, "under", price="mean").value == 0.0


def test_the_weight_is_recovered_when_the_model_knows_something() -> None:
    fit = fit_price_model(simulated(20_000, weight=0.6, seed=1))
    assert fit.weight.value == pytest.approx(0.6, abs=3 * fit.weight.error)
    assert fit.weight.value > 5 * fit.weight.error


def test_an_under_bias_in_the_prices_is_not_credited_to_the_model() -> None:
    fit = fit_price_model(simulated(20_000, weight=0.0, under_bias=0.15, seed=2))
    assert abs(fit.weight.value) < 3 * fit.weight.error


def test_a_push_does_not_enter_the_weight() -> None:
    props = simulated(2_000, weight=0.6, seed=3)
    pushes = [prop(winner="push", day=day, gap=4.0) for day in range(100)]
    assert fit_price_model(props + pushes).weight.n == 2_000


def test_too_few_props_give_no_weight() -> None:
    assert fit_price_model(simulated(100, weight=0.6, seed=4)) is None


def test_a_model_with_information_gains_and_earns_on_the_next_season() -> None:
    score = score_holdout(
        simulated(20_000, weight=0.8, seed=5), simulated(20_000, weight=0.8, seed=6)
    )
    assert score.gain.value > 3 * score.gain.error
    assert score.bets.value > 2 * score.bets.error
    assert 0 < score.bets.n < 20_000


def test_a_model_without_information_neither_gains_nor_finds_bets() -> None:
    score = score_holdout(
        simulated(20_000, weight=0.0, seed=7), simulated(20_000, weight=0.0, seed=8)
    )
    assert score.gain.value < 2 * score.gain.error
    assert score.bets is None or score.bets.n < 400


def test_a_bias_in_the_prices_shows_up_as_bets_that_need_no_model() -> None:
    score = score_holdout(
        simulated(20_000, weight=0.0, under_bias=0.4, seed=9),
        simulated(20_000, weight=0.0, under_bias=0.4, seed=10),
    )
    assert score.gain.value < 2 * score.gain.error
    assert score.price_only_bets.value > 2 * score.price_only_bets.error


def timed_row(
    point: str, *, tip: datetime, minutes_out: float = 0.0, report: bool = True
) -> LabeledRow:
    features = zero_features(20.0) | {
        "team_missing_min_out": minutes_out,
        "injury_report_available": float(report),
    }
    base = labeled_row(snapshot_point=point, features=features, actual=LINE + 1)
    hours = {"12h": 12, "6h": 6, "3h": 3, "1h": 1}[point]
    return LabeledRow(
        **{
            name: getattr(base, name)
            for name in LabeledRow.__slots__
            if name not in ("tip_utc", "as_of")
        },
        tip_utc=tip,
        as_of=tip - timedelta(hours=hours),
    )


ON_THE_HOUR = datetime(2023, 11, 2, 0, 0, tzinfo=UTC)
HALF_PAST = datetime(2023, 11, 2, 0, 30, tzinfo=UTC)


def test_only_minutes_that_went_out_since_the_last_decision_time_are_new() -> None:
    rows = [
        timed_row("12h", tip=HALF_PAST, minutes_out=30.0),
        timed_row("6h", tip=HALF_PAST, minutes_out=30.0),
        timed_row("3h", tip=HALF_PAST, minutes_out=64.0),
        timed_row("1h", tip=HALF_PAST, minutes_out=34.0),
    ]
    found = newly_out_minutes(reversed(rows))
    assert [found[(1, 101, "pts", point)] for point in ("12h", "6h", "3h", "1h")] == [0, 0, 34, 0]


def test_an_absence_is_not_new_when_there_was_no_earlier_report_to_compare() -> None:
    rows = [
        timed_row("12h", tip=HALF_PAST, report=False),
        timed_row("6h", tip=HALF_PAST, minutes_out=30.0),
    ]
    assert newly_out_minutes(rows)[(1, 101, "pts", "6h")] == 0


def test_a_labeled_row_is_joined_to_its_line_and_prices() -> None:
    rows = [timed_row("12h", tip=HALF_PAST), timed_row("6h", tip=HALF_PAST)]
    lines = {(1, 101, "pts", point): LINE for point in ("12h", "6h")}
    quotes = {(1, 101, "pts", "12h"): [quote(-150, 130, vendor="DraftKings")]}
    joined = price_props(rows, [18.0, 25.0], lines, quotes, newly_out={(1, 101, "pts", "12h"): 7.0})
    assert joined.n_unpriced == 1
    (only,) = joined.props
    assert (only.line, only.prediction, only.actual) == (LINE, 18.0, LINE + 1)
    assert only.fair_over == pytest.approx(0.6 / (0.6 + 100 / 230))
    assert only.mean == Payout(over=pytest.approx(100 / 150), under=pytest.approx(1.3))
    assert only.new_minutes_out == 7.0


def test_a_prediction_on_the_line_is_not_a_bet() -> None:
    rows = [timed_row("12h", tip=HALF_PAST)]
    key = (1, 101, "pts", "12h")
    quotes = {key: [quote(-110, -110, vendor="DraftKings")]}
    joined = price_props(rows, [LINE], {key: LINE}, quotes, newly_out={})
    assert (joined.props, joined.n_unpriced) == ((), 0)


@pytest.mark.parametrize(
    ("tip", "clean"), [(ON_THE_HOUR, False), (HALF_PAST, True)], ids=["19:00", "19:30"]
)
def test_a_cutoff_early_in_the_hour_may_have_read_a_report_from_the_future(
    tip: datetime, clean: bool
) -> None:
    key = (1, 101, "pts", "1h")
    quotes = {key: [quote(-110, -110, vendor="DraftKings")]}
    joined = price_props([timed_row("1h", tip=tip)], [25.0], {key: LINE}, quotes, newly_out={})
    assert joined.props[0].clean_injury_clock is clean


def test_regions_pick_out_their_own_props() -> None:
    fresh = prop(market="stl", snapshot_point="6h", new_minutes_out=NEW_ABSENCE_MINUTES)
    leaked = prop(market="stl", new_minutes_out=NEW_ABSENCE_MINUTES, clean_injury_clock=False)
    old_news = prop(new_minutes_out=NEW_ABSENCE_MINUTES - 1)
    assert [name for name, holds in REGIONS.items() if holds(fresh)] == [
        "all",
        "stl",
        "6h",
        "clean_injury_clock",
        "new_absence",
    ]
    assert not REGIONS["new_absence"](leaked)
    assert not REGIONS["new_absence"](old_news)
