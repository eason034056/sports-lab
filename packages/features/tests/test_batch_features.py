"""Batch roster features match the per-game builder and stay point-in-time."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from features import build_roster_features, build_roster_features_for_cutoffs

TIP = datetime(2024, 1, 15, 0, 0, tzinfo=UTC)
PRIOR = datetime(2024, 1, 10, 0, 0, tzinfo=UTC)
VISIBLE = datetime(2024, 1, 1, 0, 0, tzinfo=UTC)


def _seed(conn: object) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO teams (team_id, abbreviation, full_name)
        VALUES (1, 'HOM', 'Home'), (2, 'AWY', 'Away')
        """
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, team_id)
        VALUES (10, 'Home', 'Star', 'Home Star', 1), (11, 'Away', 'Star', 'Away Star', 2)
        """
    )
    for game_id, tip in ((1, PRIOR), (2, TIP)):
        conn.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO games (
                game_id, season, season_type, tip_utc, status,
                home_team_id, away_team_id, available_at
            ) VALUES (%s, '2023-24', 'regular', %s, 'Final', 1, 2, %s)
            """,
            (game_id, tip, VISIBLE),
        )
        game_date = conn.execute(  # type: ignore[attr-defined]
            "SELECT game_date_et FROM games WHERE game_id = %s",
            (game_id,),
        ).fetchone()["game_date_et"]
        for player_id, pts in ((10, 20.0), (11, 12.0)):
            conn.execute(  # type: ignore[attr-defined]
                """
                INSERT INTO player_game_stats (
                    game_id, player_id, game_date_et, starter, "min",
                    pts, reb, ast, fg3m, stl, blk, available_at, team_id
                ) VALUES (%s, %s, %s, true, 30, %s, 4, 3, 1, 1, 0, %s,
                    (SELECT team_id FROM players WHERE player_id = %s))
                """,
                (game_id, player_id, game_date, pts, tip, player_id),
            )


def test_batch_roster_features_match_single_game_builder(conn: object) -> None:
    _seed(conn)
    as_of = TIP - timedelta(hours=12)
    single = build_roster_features(conn, 2, as_of, "12h", markets=("pts",))
    batched = build_roster_features_for_cutoffs(
        conn,
        ((2, as_of, "12h"),),
        markets=("pts",),
    )
    assert {(row.player_id, row.market) for row in batched} == {
        (row.player_id, row.market) for row in single
    }
    by_player = {row.player_id: dict(row.features) for row in single}
    for row in batched:
        assert dict(row.features) == by_player[row.player_id]


def test_batch_features_do_not_see_later_box_scores(conn: object) -> None:
    _seed(conn)
    early = TIP - timedelta(hours=12)
    before = build_roster_features_for_cutoffs(conn, ((2, early, "12h"),), markets=("pts",))
    conn.execute(  # type: ignore[attr-defined]
        "UPDATE player_game_stats SET pts = pts + 50 WHERE game_id = 1"
    )
    after = build_roster_features_for_cutoffs(conn, ((2, early, "12h"),), markets=("pts",))
    packed_before = [tuple(sorted(row.features.items())) for row in before]
    packed_after = [tuple(sorted(row.features.items())) for row in after]
    assert packed_before != packed_after
    later_tip = TIP + timedelta(days=3)
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (3, '2023-24', 'regular', %s, 'Final', 1, 2, %s)
        """,
        (later_tip, later_tip - timedelta(days=1)),
    )
    game_date = conn.execute(  # type: ignore[attr-defined]
        "SELECT game_date_et FROM games WHERE game_id = 3"
    ).fetchone()["game_date_et"]
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO player_game_stats (
            game_id, player_id, game_date_et, starter, "min",
            pts, reb, ast, fg3m, stl, blk, available_at, team_id
        ) VALUES (3, 10, %s, true, 30, 99, 4, 3, 1, 1, 0, %s,
            (SELECT team_id FROM players WHERE player_id = 10))
        """,
        (game_date, later_tip),
    )
    unchanged = build_roster_features_for_cutoffs(conn, ((2, early, "12h"),), markets=("pts",))
    packed_unchanged = [tuple(sorted(row.features.items())) for row in unchanged]
    assert packed_unchanged == packed_after
