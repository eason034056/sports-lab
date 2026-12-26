"""The last-10 spread uses the same games as the L10 hit count."""

from __future__ import annotations

import pytest
from publish.form import last_ten_std


def _game(pts: float, *, minutes: float = 30) -> dict[str, object]:
    return {"minutes": minutes, "stats": {"pts": pts}}


def test_std_is_the_sample_standard_deviation() -> None:
    games = [_game(30), _game(20)] * 5
    assert last_ten_std(games, "pts", prediction=0) == pytest.approx(5.270, abs=0.001)


def test_std_ignores_games_older_than_the_last_ten() -> None:
    recent = [_game(30), _game(20)] * 5
    assert last_ten_std([*recent, _game(90)], "pts", prediction=0) == last_ten_std(
        recent, "pts", prediction=0
    )


def test_std_skips_games_with_no_minutes() -> None:
    games = [_game(30), _game(0, minutes=0), _game(20)]
    assert last_ten_std(games, "pts", prediction=0) == pytest.approx(7.071, abs=0.001)


@pytest.mark.parametrize("games", [[], [_game(20)], [_game(20), _game(0, minutes=0)]])
def test_std_is_null_with_fewer_than_two_played_games(games: list[dict[str, object]]) -> None:
    assert last_ten_std(games, "pts", prediction=25) is None


def test_identical_games_fall_back_to_the_floor() -> None:
    assert last_ten_std([_game(0)] * 10, "pts", prediction=0.9) == pytest.approx(0.730, abs=0.001)


def test_the_floor_replaces_a_smaller_spread_and_leaves_a_larger_one() -> None:
    games = [_game(30), _game(20)] * 5
    assert last_ten_std(games, "pts", prediction=25) == pytest.approx(5.270, abs=0.001)
    assert last_ten_std(games, "pts", prediction=64) == pytest.approx(6.160, abs=0.001)


def test_a_negative_prediction_has_no_floor() -> None:
    assert last_ten_std([_game(0)] * 10, "pts", prediction=-0.1) == 0
