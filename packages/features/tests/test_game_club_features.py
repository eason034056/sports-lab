"""Past games keep the club from that game. Upcoming games use the club today."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from features import (
    build_roster_features,
    build_roster_features_for_cutoffs,
    iter_roster_features_for_cutoffs,
)

HOME, AWAY, OUTSIDE = 1, 2, 3
HOME_STAR, HOME_MATE = 10, 11
AWAY_STAR, AWAY_MATE = 20, 21
OUTSIDE_STAR, OUTSIDE_MATE = 30, 31
CLUB_THEN = {
    HOME_STAR: HOME,
    HOME_MATE: HOME,
    AWAY_STAR: AWAY,
    AWAY_MATE: AWAY,
    OUTSIDE_STAR: OUTSIDE,
    OUTSIDE_MATE: OUTSIDE,
}
TARGET_GAME = 3
TIP = datetime(2026, 3, 1, 0, 0, tzinfo=UTC)
AS_OF = TIP - timedelta(hours=12)
VISIBLE = datetime(2026, 2, 1, 0, 0, tzinfo=UTC)


def _seed(conn: object) -> None:
    """Home and Outside score 34 each in game 1. Away and Outside score 30 each in game 2."""
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO teams (team_id, abbreviation, full_name)
        VALUES (1, 'HOM', 'Home'), (2, 'AWY', 'Away'), (3, 'OUT', 'Outside')
        """
    )
    for player_id, club in CLUB_THEN.items():
        conn.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO players (player_id, first_name, last_name, full_name, team_id)
            VALUES (%s, 'Some', 'Player', 'Some Player', %s)
            """,
            (player_id, club),
        )
    _game(conn, 1, TIP - timedelta(days=19), HOME, OUTSIDE)
    _game(conn, 2, TIP - timedelta(days=17), AWAY, OUTSIDE)
    _game(conn, TARGET_GAME, TIP, HOME, AWAY)
    for game_id, player_id, pts in (
        (1, HOME_STAR, 20),
        (1, HOME_MATE, 14),
        (1, OUTSIDE_STAR, 25),
        (1, OUTSIDE_MATE, 9),
        (2, AWAY_STAR, 18),
        (2, AWAY_MATE, 12),
        (2, OUTSIDE_STAR, 22),
        (2, OUTSIDE_MATE, 8),
    ):
        _box(conn, game_id, player_id, pts)


def _game(conn: object, game_id: int, tip: datetime, home: int, away: int) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (%s, '2025-26', 'regular', %s, 'Final', %s, %s, %s)
        """,
        (game_id, tip, home, away, VISIBLE),
    )


def _box(conn: object, game_id: int, player_id: int, pts: float) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO player_game_stats (
            game_id, player_id, game_date_et, starter, "min",
            pts, reb, ast, fg3m, stl, blk, available_at, team_id
        )
        SELECT game_id, %s, game_date_et, TRUE, 30, %s, 4, 3, 1, 1, 0,
               tip_utc + interval '4 hours', %s
        FROM games WHERE game_id = %s
        """,
        (player_id, pts, CLUB_THEN[player_id], game_id),
    )


def _move(conn: object, player_id: int, club: int | None) -> None:
    conn.execute(  # type: ignore[attr-defined]
        "UPDATE players SET team_id = %s WHERE player_id = %s", (club, player_id)
    )


def _row(conn: object, player_id: int):
    rows = build_roster_features(
        conn, TARGET_GAME, AS_OF, "12h", markets=("pts",), extra_player_ids=(player_id,)
    )
    return next(row for row in rows if row.player_id == player_id)


def test_later_moves_do_not_change_past_team_totals(conn: object) -> None:
    _seed(conn)
    before = dict(_row(conn, HOME_STAR).features)
    assert before["team_pts_mean_5"] == 34.0
    assert before["opp_pts_allowed_mean_5"] == 30.0

    _move(conn, HOME_MATE, OUTSIDE)
    _move(conn, OUTSIDE_STAR, HOME)
    _move(conn, OUTSIDE_MATE, None)
    _move(conn, AWAY_STAR, OUTSIDE)
    _move(conn, AWAY_MATE, None)

    assert dict(_row(conn, HOME_STAR).features) == before


def test_upcoming_game_uses_the_current_club(conn: object) -> None:
    _seed(conn)
    _move(conn, OUTSIDE_STAR, HOME)

    row = _row(conn, OUTSIDE_STAR)

    assert (row.team_id, row.opponent_team_id) == (HOME, AWAY)
    assert row.features["is_home"] == 1.0
    assert row.features["team_pts_mean_5"] == 34.0
    assert row.features["player_target_mean_5"] == 23.5


def test_known_game_club_wins_over_the_current_club(conn: object) -> None:
    _seed(conn)
    before = _row(conn, HOME_STAR)
    _move(conn, HOME_STAR, OUTSIDE)

    (batch,) = iter_roster_features_for_cutoffs(
        conn,
        ((TARGET_GAME, AS_OF, "12h"),),
        markets=("pts",),
        extra_player_ids_by_game={TARGET_GAME: (HOME_STAR,)},
        clubs_by_game={TARGET_GAME: {HOME_STAR: HOME}},
    )
    after = next(row for row in batch if row.player_id == HOME_STAR)

    assert (after.team_id, after.opponent_team_id) == (HOME, AWAY)
    assert dict(after.features) == dict(before.features)


def test_batched_rows_match_single_rows_after_moves(conn: object) -> None:
    _seed(conn)
    _move(conn, HOME_MATE, OUTSIDE)
    _move(conn, OUTSIDE_STAR, HOME)

    single = build_roster_features(conn, TARGET_GAME, AS_OF, "12h", markets=("pts",))
    batched = build_roster_features_for_cutoffs(
        conn, ((TARGET_GAME, AS_OF, "12h"),), markets=("pts",)
    )

    assert [(row.player_id, dict(row.features)) for row in batched] == [
        (row.player_id, dict(row.features)) for row in single
    ]
    assert {row.features["team_pts_mean_5"] for row in batched if row.team_id == HOME} == {34.0}
