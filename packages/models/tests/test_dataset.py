"""Point-in-time labeled rows built on features.build_features."""

from __future__ import annotations

import struct
from datetime import UTC, datetime, timedelta

import pytest
from features import FEATURE_NAMES, build_features
from models import EvalPoint, build_labeled_rows
from slate import seed_market_cases, shift_season


def _pack(rows, game_id: int, market: str) -> bytes:
    chosen = [
        row
        for row in rows
        if row.game_id == game_id and row.market == market and row.snapshot_point == "12h"
    ]
    assert len(chosen) == 1
    values = [chosen[0].features[name] for name in FEATURE_NAMES]
    return b"".join(struct.pack("<d", value) for value in values)


def test_labeled_rows_follow_the_builder_and_the_box_score(conn: object) -> None:
    """Outcomes skip a null component and a zero-minute player.

    ``actual`` is the sum of ``MARKET_COMPONENTS``. A null component drops
    that market. ``min == 0`` drops the player when ``skip_zero_minutes`` is
    left on. A game with no box score is unlabeled and is left out. The line
    stays off the feature map.
    """
    seed_market_cases(conn)
    rows = build_labeled_rows(conn)
    by_player = {}
    for row in rows:
        if row.game_id == 1:
            by_player.setdefault(row.player_id, set()).add(row.market)
    assert by_player[101] == {
        "pts",
        "reb",
        "ast",
        "fg3m",
        "stl",
        "blk",
        "pr",
        "pa",
        "ra",
        "pra",
    }
    assert 102 not in by_player
    assert by_player[103] == {"reb", "ast", "fg3m", "stl", "blk", "ra"}
    star = [row for row in rows if row.game_id == 1 and row.player_id == 101]
    pts = next(row for row in star if row.market == "pts" and row.snapshot_point == "12h")
    pra = next(row for row in star if row.market == "pra" and row.snapshot_point == "12h")
    assert pts.actual == 10.0
    assert pra.actual == 16.0
    assert pra.components["pts"] == 10.0
    assert set(pra.component_features) == {"pts", "reb", "ast"}
    assert "line" not in pts.features
    assert pts.line == 8.5
    game_3 = [row for row in rows if row.game_id == 3]
    assert game_3
    assert all(row.line is None for row in game_3)
    assert all(row.game_id != 4 for row in rows)
    as_of = pts.as_of
    direct = build_features(conn, as_of, snapshot_point="12h", markets=("pts",))
    match = next(row for row in direct if row.game_id == 1 and row.player_id == 101)
    assert dict(pts.features) == dict(match.features)
    kept = build_labeled_rows(conn, markets=("pts",), skip_zero_minutes=False)
    assert any(row.player_id == 102 and row.market == "pts" for row in kept)


def test_later_box_scores_do_not_change_earlier_features(conn: object) -> None:
    seed_market_cases(conn)
    before = build_labeled_rows(conn, markets=("pts",))
    packed = _pack(before, 1, "pts")
    shift_season(conn, "2024-25", pts_delta=80.0, line_delta=25.0)
    after = build_labeled_rows(conn, markets=("pts",))
    assert _pack(after, 1, "pts") == packed
    before_actual = next(row.actual for row in before if row.game_id == 2)
    after_actual = next(row.actual for row in after if row.game_id == 2)
    assert after_actual == before_actual + 80.0


def test_a_later_trade_does_not_change_labeled_features(conn: object) -> None:
    seed_market_cases(conn)
    before = build_labeled_rows(conn, markets=("pts", "pra"))
    second_game = next(row for row in before if row.game_id == 2 and row.market == "pts")
    assert second_game.features["is_home"] == 1.0
    assert second_game.features["team_pts_mean_5"] == 19.0
    conn.execute(
        "INSERT INTO teams (team_id, abbreviation, full_name) VALUES (30, 'NEW', 'New Team')"
    )
    conn.execute("UPDATE players SET team_id = 30 WHERE player_id = 101")
    conn.execute("UPDATE players SET team_id = 20 WHERE player_id = 102")
    conn.execute("UPDATE players SET team_id = NULL WHERE player_id = 103")
    after = build_labeled_rows(conn, markets=("pts", "pra"))
    assert [(row.game_id, row.player_id, row.market, row.snapshot_point) for row in after] == [
        (row.game_id, row.player_id, row.market, row.snapshot_point) for row in before
    ]
    assert [dict(row.features) for row in after] == [dict(row.features) for row in before]


def test_training_rows_need_the_club_from_each_game(conn: object) -> None:
    seed_market_cases(conn)
    conn.execute("UPDATE player_game_stats SET team_id = NULL WHERE game_id = 2")
    with pytest.raises(ValueError, match="game 2 player 101 has no club"):
        build_labeled_rows(conn, markets=("pts",))


def test_explicit_cutoff_must_be_strictly_before_tip(conn: object) -> None:
    seed_market_cases(conn)
    tip = datetime(2023, 11, 2, 23, 0, tzinfo=UTC)
    rows = build_labeled_rows(
        conn,
        points=(EvalPoint(game_id=1, snapshot_point="12h", as_of=tip - timedelta(hours=12)),),
        markets=("pts",),
    )
    assert {row.player_id for row in rows} == {101}
    with pytest.raises(ValueError, match="as_of"):
        build_labeled_rows(
            conn,
            points=(EvalPoint(game_id=1, snapshot_point="12h", as_of=tip),),
            markets=("pts",),
        )
