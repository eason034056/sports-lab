"""A stronger player model, checked on made-up players."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest
from backtest.player_model import (
    COUNTERS,
    HISTORY_NAMES,
    MODELS,
    REPORTS,
    expected_misses,
    known_reports,
    long_history,
    predict_players,
)
from rows import labeled_row

START = date(2022, 11, 1)
UTC = UTC


def played(day: int, *, player: int = 1, actual: float, minutes: float, point: str = "1h", **more):
    when = START + timedelta(days=day)
    tip = datetime(when.year, when.month, when.day, 23, tzinfo=UTC)
    row = labeled_row(market="pts")
    return replace(
        row,
        game_id=1000 * day + player,
        player_id=player,
        snapshot_point=point,
        game_date_et=when,
        tip_utc=tip,
        as_of=tip - timedelta(hours=int(point[:-1])),
        actual=actual,
        minutes=minutes,
        **more,
    )


def column(rows, name: str) -> list[float]:
    return long_history(rows)[:, HISTORY_NAMES.index(name)].tolist()


def test_the_history_weighs_games_by_age_and_keeps_players_apart() -> None:
    rows = [
        played(0, actual=10.0, minutes=20.0),
        played(3, actual=30.0, minutes=30.0),
        played(3, player=2, actual=99.0, minutes=40.0),
        played(6, actual=0.0, minutes=10.0),
    ]
    old = 0.5 ** (1 / 40)
    assert column(rows, "minutes_40")[3] == pytest.approx((old * 20 + 30) / (old + 1))
    assert column(rows, "output_40")[3] == pytest.approx((old * 10 + 30) / (old + 1))
    assert column(rows, "rate_40")[3] == pytest.approx((old * 10 + 30) / (old * 20 + 30))
    assert column(rows, "games") == [0.0, 1.0, 0.0, 2.0]
    assert np.isnan(long_history(rows)[0, HISTORY_NAMES.index("rate_40")])


def test_a_game_of_the_day_before_is_not_used_and_one_game_counts_once() -> None:
    rows = [
        *(played(0, actual=10.0, minutes=20.0, point=point) for point in ("12h", "6h", "1h")),
        played(1, actual=50.0, minutes=20.0),
        played(2, actual=50.0, minutes=20.0),
    ]
    assert column(rows, "games") == [0.0, 0.0, 0.0, 0.0, 1.0]
    assert column(rows, "output_40")[4] == pytest.approx(10.0)


def test_the_number_of_games_stops_at_one_season() -> None:
    rows = [played(2 * number, actual=10.0, minutes=20.0) for number in range(90)]
    assert column(rows, "games") == [float(min(number, 82)) for number in range(90)]


def test_the_counts_that_never_start_again_reach_no_model() -> None:
    rows = league(seed=3)
    counted = [
        replace(row, features={**row.features, **{name: float(row.game_id) for name in COUNTERS}})
        for row in rows
    ]
    plain, other = (
        predict_players("2023-24", chosen, [row for row in chosen if row.season == "2023-24"])
        for chosen in (rows, counted)
    )
    for name in MODELS:
        assert np.array_equal(plain[name], other[name])


def test_a_later_result_changes_no_earlier_history_whatever_the_order() -> None:
    rng = np.random.default_rng(0)
    rows = [
        played(day, player=player, actual=float(rng.poisson(12)), minutes=30.0)
        for day in range(0, 60, 2)
        for player in (1, 2, 3)
    ]
    changed = [
        replace(row, actual=99.0, minutes=5.0) if row.game_date_et > START + timedelta(30) else row
        for row in rows
    ]
    until = [i for i, row in enumerate(rows) if row.game_date_et <= START + timedelta(32)]
    before, after = long_history(rows), long_history(changed)
    assert np.array_equal(before[until], after[until], equal_nan=True)
    assert not np.array_equal(before, after, equal_nan=True)
    assert np.array_equal(long_history(rows[::-1])[::-1], before, equal_nan=True)


def league(*, seed: int):
    """Players with a lasting skill that the short averages in the features do not show."""
    rng = np.random.default_rng(seed)
    rows = []
    for player in range(60):
        skill = rng.normal(15.0, 4.0)
        for number in range(100):
            season = "2022-23" if number < 60 else "2023-24"
            minutes = float(rng.uniform(20, 36))
            actual = float(max(0.0, skill * minutes / 28 + rng.normal(0, 3)))
            rows.append(
                played(3 * number, player=player, actual=actual, minutes=minutes, season=season)
            )
    return rows


@pytest.mark.parametrize("name", [name for name in MODELS if "history" in name])
def test_the_history_finds_a_lasting_skill(name: str) -> None:
    rows = league(seed=0)
    found = predict_players(
        "2023-24", rows, [r for r in rows if r.season == "2023-24"], names=[name]
    )
    actual = np.array([row.actual for row in rows if row.season == "2023-24"])
    assert np.corrcoef(found[name], actual)[0, 1] > 0.6


def test_no_result_of_the_predicted_season_reaches_the_fit() -> None:
    rows = league(seed=1)
    upcoming = [row for row in rows if row.season == "2023-24"]
    last = max(row.game_date_et for row in upcoming)
    changed = [
        replace(row, actual=row.actual + 50.0) if row.game_date_et == last else row for row in rows
    ]
    first = predict_players("2023-24", rows, upcoming)
    second = predict_players("2023-24", changed, upcoming)
    assert set(first) == set(MODELS)
    for name in MODELS:
        assert np.array_equal(first[name], second[name])


def test_only_the_model_without_reports_ignores_the_injury_report() -> None:
    # With a clean injury clock every other model reads the report of the row itself.
    rows = [replace(row, as_of=row.as_of.replace(minute=30)) for row in league(seed=4)]
    rng = np.random.default_rng(0)
    changed = [
        replace(row, features={**row.features, **{name: rng.normal() for name in REPORTS}})
        for row in rows
    ]
    plain, other = (
        predict_players("2023-24", chosen, [row for row in chosen if row.season == "2023-24"])
        for chosen in (rows, changed)
    )
    for name in MODELS:
        assert np.array_equal(plain[name], other[name]) == (name == "history_no_reports")
    for name in ("history", "history_no_reports"):
        before, after = (
            expected_misses(
                "2023-24", chosen, [row for row in chosen if row.season == "2023-24"], name=name
            )
            for chosen in (rows, changed)
        )
        assert np.array_equal(before, after) == (name == "history_no_reports")


def test_a_report_that_may_be_too_new_is_replaced_by_the_one_before() -> None:
    def at(minute: int, point: str, report: float) -> object:
        row = played(10, actual=1.0, minutes=30.0, point=point)
        features = {**row.features, **dict.fromkeys(REPORTS, report)}
        return replace(row, as_of=row.as_of.replace(minute=minute), features=features)

    # The order of the rows does not matter.
    late = [at(10, "1h", 1.0), at(10, "12h", 12.0), at(10, "3h", 3.0), at(10, "6h", 6.0)]
    assert known_reports(late).tolist() == [[value] * 10 for value in (3.0, 0.0, 6.0, 12.0)]
    clean = [at(30, "1h", 1.0), at(30, "12h", 12.0), at(30, "3h", 3.0)]
    assert known_reports(clean).tolist() == [[value] * 10 for value in (1.0, 12.0, 3.0)]
    # Another player of the same game does not lend a report.
    other = replace(late[2], player_id=2)
    assert known_reports([late[0], other]).tolist() == [[0.0] * 10] * 2


@pytest.mark.parametrize("name", ["history_known_reports", "history_monthly"])
def test_a_report_that_may_be_too_new_reaches_no_prediction(name: str) -> None:
    rng = np.random.default_rng(0)

    def noisy(row: object) -> object:
        return replace(row, features={**row.features, **{n: rng.normal() for n in REPORTS}})

    rows = [noisy(row) for row in league(seed=4)]
    last = [replace(row, snapshot_point="3h", as_of=row.as_of - timedelta(hours=2)) for row in rows]
    rows += [noisy(row) for row in last]
    for point, changes in (("1h", False), ("3h", True)):
        changed = [noisy(row) if row.snapshot_point == point else row for row in rows]
        before, after = (
            predict_players(
                "2023-24",
                chosen,
                [r for r in chosen if (r.season, r.snapshot_point) == ("2023-24", "1h")],
                names=[name],
            )[name]
            for chosen in (rows, changed)
        )
        assert np.array_equal(before, after) != changes


def test_the_monthly_model_learns_from_the_months_before() -> None:
    # In the new season everyone scores 20 more.
    rows = [
        replace(row, actual=row.actual + 20.0 * (row.season == "2023-24")) for row in league(seed=6)
    ]
    upcoming = [row for row in rows if row.season == "2023-24"]
    months = sorted({(row.game_date_et.year, row.game_date_et.month) for row in upcoming})
    actual = np.array([row.actual for row in upcoming])

    def error(found: np.ndarray, month: tuple[int, int]) -> float:
        use = [(row.game_date_et.year, row.game_date_et.month) == month for row in upcoming]
        return float(np.abs(found - actual)[use].mean())

    names = ["history_known_reports", "history_monthly"]
    found = predict_players("2023-24", rows, upcoming, names=names)
    once, monthly = (found[name] for name in names)
    first = [(row.game_date_et.year, row.game_date_et.month) == months[0] for row in upcoming]
    assert np.array_equal(once[first], monthly[first])
    assert error(monthly, months[-1]) < 0.7 * error(once, months[-1])


@pytest.mark.parametrize(("late", "known"), [(0, True), (1, False)])
def test_the_monthly_model_reads_no_result_that_may_still_be_open(late: int, known: bool) -> None:
    # The last games of May are on the 30th, or on the 31st when everything is a day later.
    rows = [
        replace(row, game_date_et=row.game_date_et + timedelta(days=late)) for row in league(seed=7)
    ]
    last = date(2023, 5, 30 + late)
    assert last in {row.game_date_et for row in rows}
    changed = [
        replace(row, actual=row.actual + 50.0)
        if row.game_date_et == last and row.player_id < 30
        else row
        for row in rows
    ]
    # Only the fit can carry these results to the other players.
    others = [row for row in rows if row.season == "2023-24" and row.player_id >= 30]
    before, after = (
        predict_players("2023-24", chosen, others, names=["history_monthly"])["history_monthly"]
        for chosen in (rows, changed)
    )
    month = np.array([row.game_date_et.month for row in others])
    assert np.array_equal(before[month < 6], after[month < 6])
    assert np.array_equal(before[month == 6], after[month == 6]) != known
    assert not np.array_equal(before[month == 7], after[month == 7])


def test_a_product_has_no_expected_misses() -> None:
    with pytest.raises(ValueError, match="predicts the total"):
        expected_misses("2023-24", [], [], name="history_by_minute")


def test_the_expected_miss_is_larger_for_a_wild_player() -> None:
    rng = np.random.default_rng(5)
    rows = [
        replace(row, actual=max(0.0, row.actual + (row.player_id % 2) * rng.normal(0, 9)))
        for row in league(seed=5)
    ]
    # The number of games is the same for both kinds, so only the features can tell them apart.
    rows = [
        replace(row, features={**row.features, "is_home": float(row.player_id % 2)}) for row in rows
    ]
    upcoming = [row for row in rows if row.season == "2023-24"]
    misses = expected_misses("2023-24", rows, upcoming)
    wild = np.array([row.player_id % 2 == 1 for row in upcoming])
    assert misses.min() > 0
    assert misses[wild].mean() > 1.5 * misses[~wild].mean()
    last = max(row.game_date_et for row in upcoming)
    changed = [
        replace(row, actual=row.actual + 50.0) if row.game_date_et == last else row for row in rows
    ]
    for name in ("history", "history_no_reports"):
        before, after = (
            expected_misses("2023-24", chosen, upcoming, name=name) for chosen in (rows, changed)
        )
        assert np.array_equal(before, after)


def test_the_plain_model_does_not_see_the_history() -> None:
    rows = league(seed=2)
    upcoming = [row for row in rows if row.season == "2023-24"]
    # Every feature is the same for every player, so only the history can tell them apart.
    found = predict_players("2023-24", rows, upcoming, names=["more_trees", "history"])
    assert np.ptp(found["more_trees"]) == pytest.approx(0.0, abs=1e-9)
    assert np.ptp(found["history"]) > 1.0
