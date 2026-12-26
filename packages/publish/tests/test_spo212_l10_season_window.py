"""Published L10 uses the target game's current season, matching gamelog."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from math import sqrt
from statistics import stdev

import pytest
from gamelog.query import COUNTING_SEASON_TYPES
from publish.build import build_publication
from publish.form import form_at_line, last_ten_std
from publish.query import load_form_games
from publish_db import admin_url, conn, migrated_database
from publish_seed import (
    GAME_ID,
    NOW,
    PLAYER_ID,
    TIP,
    VISIBLE,
    as_of,
    insert_snapshot,
    seed_box,
    seed_club,
    seed_game,
    seed_models,
)

# Imported fixtures stay in this module so pytest registers them here.
_FIXTURES = (admin_url, conn, migrated_database)

AS_OF = as_of(TIP, "6h")
LINE = 25.5
PREDICTION = 28.5
PRIOR_SEASON = "2024-25"
CURRENT_SEASON = "2025-26"
PRIOR_TIP = datetime(2025, 3, 15, 0, 30, tzinfo=UTC)


def _pts_game(
    pts: float,
    *,
    minutes: float = 32,
    season: str = CURRENT_SEASON,
) -> dict[str, object]:
    return {"minutes": minutes, "season": season, "stats": {"pts": pts}}


def _seed_target(conn: object) -> None:
    seed_models(conn)
    seed_club(conn)
    seed_game(conn, GAME_ID, TIP)
    insert_snapshot(conn, market="pts", point="6h", prediction=PREDICTION)


def _insert_history_game(
    conn: object,
    game_id: int,
    tip: datetime,
    pts: float,
    *,
    season: str = CURRENT_SEASON,
    season_type: str = "regular",
    minutes: float = 32,
    game_stamp: datetime = VISIBLE,
    box_stamp: datetime = VISIBLE,
    status: str = "Final",
) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (
            %(game_id)s, %(season)s, %(season_type)s, %(tip)s, %(status)s,
            1, 2, %(stamp)s
        )
        """,
        {
            "game_id": game_id,
            "season": season,
            "season_type": season_type,
            "tip": tip,
            "status": status,
            "stamp": game_stamp,
        },
    )
    seed_box(conn, game_id, pts, box_stamp, minutes=minutes)


def _prior_season_games(conn: object, count: int, *, start_id: int = 200) -> None:
    for index in range(count):
        _insert_history_game(
            conn,
            start_id + index,
            PRIOR_TIP + timedelta(days=index),
            99.0,
            season=PRIOR_SEASON,
        )


def _current_season_games(
    conn: object,
    points: list[float],
    *,
    start_id: int = 1,
    start_tip: datetime | None = None,
) -> None:
    first = start_tip or datetime(2026, 2, 10, 0, 30, tzinfo=UTC)
    for index, pts in enumerate(points):
        _insert_history_game(conn, start_id + index, first + timedelta(days=index), pts)


def _published_pts(conn: object) -> tuple[dict, dict]:
    publication = build_publication(conn, now=NOW)
    game = publication.games[(str(GAME_ID), "6h")]
    prop = next(item for item in game["props"] if item["market"] == "pts")
    form = next(item for item in game["form"] if item["market"] == "pts")
    return prop, form


def _expected_std(values: list[float], prediction: float = PREDICTION) -> float:
    floor = 0.77 * sqrt(max(prediction, 0.0))
    return round(max(stdev(values), floor), 3)


def test_prior_season_only_publishes_empty_l10(conn: object) -> None:
    """A player with no current-season appearance has an empty L10 window."""
    _seed_target(conn)
    _prior_season_games(conn, 10)
    prop, form = _published_pts(conn)
    assert prop["l10_n"] == 0
    assert prop["l10_hits"] == 0
    assert prop["l10_pushes"] == 0
    assert prop["std_10"] is None
    assert form["l10_n"] == 0
    assert form["l10_hits"] == 0
    assert form["l10_unders"] == 0
    assert form["l10_pushes"] == 0
    assert form["average"] is None
    assert form["delta"] is None
    assert form["form"] == "0/0"


def test_one_current_season_game_does_not_backfill_prior_season(conn: object) -> None:
    _seed_target(conn)
    _prior_season_games(conn, 10)
    _current_season_games(conn, [30.0])
    prop, form = _published_pts(conn)
    assert prop["l10_n"] == 1
    assert prop["l10_hits"] == 1
    assert prop["l10_pushes"] == 0
    assert prop["std_10"] is None
    assert form["l10_n"] == 1
    assert form["average"] == 30
    assert form["delta"] == 4.5
    assert form["form"] == "1/1 · 100%"


def test_four_current_season_games_are_scored_without_prior_season(
    conn: object,
) -> None:
    current = [30.0, 20.0, 30.0, 20.0]
    _seed_target(conn)
    _prior_season_games(conn, 10)
    _current_season_games(conn, current)
    prop, form = _published_pts(conn)
    newest_first = list(reversed(current))
    assert prop["l10_n"] == 4
    assert prop["l10_hits"] == 2
    assert prop["l10_pushes"] == 0
    assert prop["std_10"] == pytest.approx(_expected_std(newest_first), abs=0.001)
    assert form["l10_n"] == 4
    assert form["l10_hits"] == 2
    assert form["l10_unders"] == 2
    assert form["l10_pushes"] == 0
    assert form["average"] == 25
    assert form["delta"] == -0.5
    assert form["form"] == "2/4 · 50%"


def test_more_than_ten_current_season_games_keep_the_newest_ten(conn: object) -> None:
    older_current = [99.0, 99.0]
    newest_ten = [30.0, 20.0] * 5
    _seed_target(conn)
    _prior_season_games(conn, 4)
    _current_season_games(
        conn,
        older_current,
        start_id=1,
        start_tip=datetime(2026, 1, 5, 0, 30, tzinfo=UTC),
    )
    _current_season_games(
        conn,
        newest_ten,
        start_id=20,
        start_tip=datetime(2026, 2, 10, 0, 30, tzinfo=UTC),
    )
    prop, form = _published_pts(conn)
    window = list(reversed(newest_ten))
    assert prop["l10_n"] == 10
    assert prop["l10_hits"] == 5
    assert prop["l10_pushes"] == 0
    assert prop["std_10"] == pytest.approx(_expected_std(window), abs=0.001)
    assert form["average"] == 25
    assert form["l10_n"] == 10


def test_zero_minute_current_season_games_stay_out_of_l10(conn: object) -> None:
    _seed_target(conn)
    _prior_season_games(conn, 3)
    _insert_history_game(
        conn,
        1,
        datetime(2026, 2, 10, 0, 30, tzinfo=UTC),
        99.0,
        minutes=0,
    )
    _insert_history_game(conn, 2, datetime(2026, 2, 11, 0, 30, tzinfo=UTC), 30.0)
    _insert_history_game(conn, 3, datetime(2026, 2, 12, 0, 30, tzinfo=UTC), 20.0)
    prop, form = _published_pts(conn)
    assert prop["l10_n"] == 2
    assert prop["l10_hits"] == 1
    assert form["average"] == 25
    assert prop["std_10"] == pytest.approx(_expected_std([20.0, 30.0]), abs=0.001)


def test_point_in_time_cutoffs_still_hide_late_or_future_games(conn: object) -> None:
    _seed_target(conn)
    _prior_season_games(conn, 8)
    _insert_history_game(conn, 1, datetime(2026, 2, 10, 0, 30, tzinfo=UTC), 30.0)
    _insert_history_game(conn, 2, datetime(2026, 2, 11, 0, 30, tzinfo=UTC), 20.0)
    late_box = AS_OF + timedelta(minutes=5)
    _insert_history_game(
        conn,
        3,
        datetime(2026, 2, 12, 0, 30, tzinfo=UTC),
        99.0,
        box_stamp=late_box,
    )
    late_game = AS_OF + timedelta(minutes=5)
    _insert_history_game(
        conn,
        4,
        datetime(2026, 2, 13, 0, 30, tzinfo=UTC),
        99.0,
        game_stamp=late_game,
    )
    _insert_history_game(conn, 5, TIP, 99.0)
    prop, form = _published_pts(conn)
    assert prop["l10_n"] == 2
    assert prop["l10_hits"] == 1
    assert form["average"] == 25
    loaded = load_form_games(
        conn,
        [PLAYER_ID],
        tip=TIP,
        as_of=AS_OF,
        season=CURRENT_SEASON,
    )
    points = [game["stats"]["pts"] for game in loaded[PLAYER_ID]]
    assert sorted(points) == [20.0, 30.0]
    assert all(game["minutes"] > 0 for game in loaded[PLAYER_ID])


def test_load_form_games_matches_gamelog_season_and_counting_types(
    conn: object,
) -> None:
    _seed_target(conn)
    _prior_season_games(conn, 2)
    _insert_history_game(
        conn,
        10,
        datetime(2025, 10, 8, 0, 30, tzinfo=UTC),
        99.0,
        season_type="preseason",
    )
    _insert_history_game(
        conn,
        11,
        datetime(2026, 2, 10, 0, 30, tzinfo=UTC),
        30.0,
        season_type="regular",
    )
    _insert_history_game(
        conn,
        12,
        datetime(2026, 2, 11, 0, 30, tzinfo=UTC),
        20.0,
        season_type="ist",
    )
    _insert_history_game(
        conn,
        13,
        datetime(2026, 2, 12, 0, 30, tzinfo=UTC),
        30.0,
        season_type="playin",
    )
    _insert_history_game(
        conn,
        14,
        datetime(2026, 2, 13, 0, 30, tzinfo=UTC),
        20.0,
        season_type="playoffs",
    )
    loaded = load_form_games(
        conn,
        [PLAYER_ID],
        tip=TIP,
        as_of=AS_OF,
        season=CURRENT_SEASON,
    )
    points = [game["stats"]["pts"] for game in loaded[PLAYER_ID]]
    assert sorted(points) == [20.0, 20.0, 30.0, 30.0]
    assert 99.0 not in points
    assert COUNTING_SEASON_TYPES == ("regular", "ist", "playin", "playoffs")
    prop, form = _published_pts(conn)
    assert prop["l10_n"] == 4
    assert form["average"] == 25


def test_form_helpers_score_only_the_requested_season() -> None:
    mixed = [
        _pts_game(30.0, season=CURRENT_SEASON),
        _pts_game(20.0, season=CURRENT_SEASON),
        _pts_game(99.0, season=PRIOR_SEASON),
        _pts_game(99.0, season=PRIOR_SEASON),
        _pts_game(0.0, minutes=0, season=CURRENT_SEASON),
    ]
    form = form_at_line(mixed, "pts", LINE, as_of=AS_OF.isoformat(), season=CURRENT_SEASON)
    assert form["l10_n"] == 2
    assert form["l10_hits"] == 1
    assert form["l10_unders"] == 1
    assert form["l10_pushes"] == 0
    assert form["average"] == 25
    assert form["delta"] == -0.5
    assert last_ten_std(
        mixed, "pts", prediction=PREDICTION, season=CURRENT_SEASON
    ) == pytest.approx(_expected_std([30.0, 20.0]), abs=0.001)
    empty = form_at_line(
        [_pts_game(99.0, season=PRIOR_SEASON)],
        "pts",
        LINE,
        as_of=AS_OF.isoformat(),
        season=CURRENT_SEASON,
    )
    assert empty["l10_n"] == 0
    assert empty["average"] is None
    assert empty["delta"] is None
    assert (
        last_ten_std(
            [_pts_game(99.0, season=PRIOR_SEASON)],
            "pts",
            prediction=PREDICTION,
            season=CURRENT_SEASON,
        )
        is None
    )
