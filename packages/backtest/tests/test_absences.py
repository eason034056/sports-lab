"""How many more teammate minutes are out than at the player's previous game."""

from __future__ import annotations

import math
from datetime import date, timedelta

import numpy as np
import pytest
from backtest.absences import absence_changes, absence_inputs
from db.constants import SNAPSHOT_POINTS
from models.contract import LabeledRow
from rows import labeled_row, zero_features


def game(
    number: int,
    minutes_out: dict[str, float | None],
    *,
    season: str = "2023-24",
    player_id: int = 101,
    market: str = "pts",
    listed: str | None = "team_teammates_out",
) -> list[LabeledRow]:
    """One game two days after the one before. ``None`` is a missing injury report.

    ``listed`` is the one status that somebody on the team has.
    """
    return [
        labeled_row(
            game_id=number,
            player_id=player_id,
            market=market,
            season=season,
            snapshot_point=point,
            game_date_et=date(2023, 11, 1) + timedelta(days=2 * number),
            features=zero_features()
            | {
                "injury_report_available": float(minutes is not None),
                "team_missing_min_out": minutes or 0.0,
            }
            | ({listed: 1.0} if listed else {}),
        )
        for point, minutes in minutes_out.items()
    ]


def always(minutes: float) -> dict[str, float | None]:
    return dict.fromkeys(SNAPSHOT_POINTS, minutes)


def test_each_decision_time_is_compared_with_one_hour_before_the_previous_tip() -> None:
    before = {"12h": 5.0, "6h": 6.0, "3h": 7.0, "1h": 10.0}
    changes = absence_changes(game(1, before) + game(2, {"12h": 10.0, "3h": 34.0, "1h": 4.0}))
    assert changes[(2, 101, "pts", "12h")] == 0.0
    assert changes[(2, 101, "pts", "3h")] == 24.0
    assert changes[(2, 101, "pts", "1h")] == -6.0


def test_only_the_last_game_counts_in_any_order_of_rows() -> None:
    rows = game(3, always(30.0)) + game(1, always(1.0)) + game(2, always(10.0))
    assert absence_changes(rows)[(3, 101, "pts", "6h")] == 20.0


def test_a_later_game_changes_nothing() -> None:
    past = game(1, always(1.0)) + game(2, always(10.0))
    known = absence_changes(past)
    assert {
        key: value
        for key, value in absence_changes(past + game(3, always(99.0))).items()
        if key in known
    } == known


def test_the_first_game_of_a_season_is_empty() -> None:
    rows = game(1, always(5.0), season="2022-23") + game(2, always(9.0))
    assert absence_changes(rows) == {}


@pytest.mark.parametrize(
    ("before", "now"),
    [
        ({"12h": 5.0, "1h": None}, {"6h": 9.0}),
        ({"12h": 5.0}, {"6h": 9.0}),
        ({"1h": 5.0}, {"6h": None}),
    ],
)
def test_an_unknown_number_is_empty_and_no_older_game_replaces_it(
    before: dict[str, float | None], now: dict[str, float | None]
) -> None:
    changes = absence_changes(game(1, always(1.0)) + game(2, before) + game(3, now))
    assert (3, 101, "pts", "6h") not in changes


def test_a_team_with_nobody_listed_is_unknown_now_and_before() -> None:
    nobody = game(2, always(0.0), listed=None)
    assert absence_changes(game(1, always(34.0)) + nobody) == {}
    # The unknown game does not let an older one take its place.
    assert absence_changes(game(1, always(34.0)) + nobody + game(3, always(9.0))) == {}


@pytest.mark.parametrize(
    "listed",
    [
        "team_teammates_out",
        "team_teammates_doubtful",
        "team_teammates_questionable",
        "player_injury_out",
        "player_injury_doubtful",
        "player_injury_questionable",
        "player_injury_probable",
    ],
)
def test_one_listed_player_shows_that_the_team_has_reported(listed: str) -> None:
    changes = absence_changes(game(1, always(34.0)) + game(2, always(0.0), listed=listed))
    assert set(changes.values()) == {-34.0}
    back = absence_changes(game(1, always(0.0), listed=listed) + game(2, always(34.0)))
    assert set(back.values()) == {34.0}


def test_a_listed_opponent_says_nothing_about_the_team() -> None:
    silent = game(2, always(0.0), listed="opp_players_out")
    assert absence_changes(game(1, always(34.0)) + silent) == {}


def test_players_and_markets_do_not_mix() -> None:
    rows = game(1, always(5.0)) + game(2, always(9.0), player_id=102)
    rows += game(2, always(9.0), market="reb")
    assert absence_changes(rows) == {}


def test_the_input_is_empty_where_the_change_is_unknown() -> None:
    from test_correction import season

    known, unknown = season(seed=1, props=2)[::4]
    column = absence_inputs({known.key: 12.0})([known, unknown], {})
    assert column.shape == (2, 1)
    assert column[0, 0] == 12.0
    assert math.isnan(column[1, 0])
    assert np.isnan(absence_inputs({})([known], {})).all()
