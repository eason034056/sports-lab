"""Roster features for players who have no median line at the snapshot."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from db.constants import MARKETS
from features import FEATURE_NAMES, build_features, build_roster_features

TIP = datetime(2026, 3, 1, 0, 0, tzinfo=UTC)
AS_OF = TIP - timedelta(hours=12)
PRIOR_TIP = datetime(2026, 2, 10, 0, 0, tzinfo=UTC)
VISIBLE = datetime(2026, 2, 1, 0, 0, tzinfo=UTC)


def _insert_slate(conn: object, *, line_at: datetime) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO teams (team_id, abbreviation, full_name)
        VALUES (1, 'HOM', 'Home'), (2, 'AWY', 'Away'), (3, 'OUT', 'Outside')
        """
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, team_id)
        VALUES
            (10, 'Home', 'Star', 'Home Star', 1),
            (11, 'Away', 'Star', 'Away Star', 2),
            (12, 'Other', 'Star', 'Other Star', 3)
        """
    )
    for game_id, tip, home, away, stamp in (
        (1, PRIOR_TIP, 1, 3, VISIBLE),
        (2, TIP, 1, 2, VISIBLE),
    ):
        conn.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO games (
                game_id, season, season_type, tip_utc, status,
                home_team_id, away_team_id, available_at
            ) VALUES (
                %(game_id)s, '2025-26', 'regular', %(tip)s, 'scheduled',
                %(home)s, %(away)s, %(stamp)s
            )
            """,
            {"game_id": game_id, "tip": tip, "home": home, "away": away, "stamp": stamp},
        )
    game_date = conn.execute(  # type: ignore[attr-defined]
        "SELECT game_date_et FROM games WHERE game_id = 1"
    ).fetchone()["game_date_et"]
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO player_game_stats (
            game_id, player_id, game_date_et, starter, "min",
            pts, reb, ast, fg3m, stl, blk, available_at, team_id
        ) VALUES
            (1, 10, %(game_date)s, TRUE, 30, 10, 4, 3, 1, 1, 0, %(stamp)s,
                (SELECT team_id FROM players WHERE player_id = 10)),
            (1, 11, %(game_date)s, TRUE, 28, 8, 3, 2, 1, 0, 0, %(stamp)s,
                (SELECT team_id FROM players WHERE player_id = 11))
        """,
        {"game_date": game_date, "stamp": VISIBLE},
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO odds_median (
            game_id, player_id, market, snapshot_point, tip_utc, line,
            book_count, bdl_overlap_book_count, vendors, available_at
        ) VALUES (
            2, 10, 'pts', '12h', %(tip)s, 22.5,
            2, 2, %(vendors)s, %(stamp)s
        )
        """,
        {"tip": TIP, "vendors": ["book_a", "book_b"], "stamp": line_at},
    )


def _vector(rows: object, player_id: int, market: str) -> tuple[float, ...]:
    matched = [row for row in rows if row.player_id == player_id and row.market == market]
    assert len(matched) == 1
    return tuple(matched[0].features[name] for name in FEATURE_NAMES)


def test_roster_features_cover_both_clubs_without_a_quote(conn: object) -> None:
    """Home and away players are scored. A quoted row matches build_features."""
    _insert_slate(conn, line_at=AS_OF - timedelta(minutes=5))
    quoted = build_features(conn, AS_OF, snapshot_point="12h", markets=("pts",))
    roster = build_roster_features(conn, 2, AS_OF, "12h")
    assert _vector(quoted, 10, "pts") == _vector(roster, 10, "pts")
    players = {row.player_id for row in roster}
    assert players == {10, 11}
    assert {row.market for row in roster if row.player_id == 11} == set(MARKETS)
    assert all(row.snapshot_point == "12h" for row in roster)
    assert all(row.as_of == AS_OF for row in roster)
    away = [row for row in roster if row.player_id == 11 and row.market == "pts"][0]
    assert away.features["is_home"] == 0.0
    home = [row for row in roster if row.player_id == 10 and row.market == "pts"][0]
    assert home.features["is_home"] == 1.0
    assert home.features["player_target_mean_10"] == 10.0


def test_roster_features_ignore_rows_published_after_as_of(conn: object) -> None:
    """A game, box score, or injury report after as_of does not change the vector."""
    _insert_slate(conn, line_at=AS_OF - timedelta(minutes=5))
    before = build_roster_features(conn, 2, AS_OF, "12h")
    leaked_tip = TIP - timedelta(days=1)
    leaked_stamp = AS_OF + timedelta(minutes=1)
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (
            50, '2025-26', 'regular', %(tip)s, 'Final',
            1, 2, %(stamp)s
        )
        """,
        {"tip": leaked_tip, "stamp": leaked_stamp},
    )
    game_date = conn.execute(  # type: ignore[attr-defined]
        "SELECT game_date_et FROM games WHERE game_id = 50"
    ).fetchone()["game_date_et"]
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO player_game_stats (
            game_id, player_id, game_date_et, starter, "min",
            pts, reb, ast, fg3m, stl, blk, available_at, team_id
        ) VALUES (
            50, 10, %(game_date)s, TRUE, 40,
            100, 20, 15, 8, 4, 3, %(stamp)s,
            (SELECT team_id FROM players WHERE player_id = 10)
        )
        """,
        {"game_date": game_date, "stamp": leaked_stamp},
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO injury_reports (url, published_at_et, sha256, s3_key, parse_status)
        VALUES (
            'https://example.test/late.pdf', %(stamp)s, %(sha)s, 'late.pdf', 'ok'
        )
        """,
        {"stamp": leaked_stamp, "sha": "cd" * 32},
    )
    report_id = conn.execute(  # type: ignore[attr-defined]
        "SELECT report_id FROM injury_reports"
    ).fetchone()["report_id"]
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO injury_report_rows (
            report_id, team_id, player_raw, player_id, status, reason, match_method
        ) VALUES (%(report_id)s, 1, 'Home Star', 10, 'Out', 'ankle', 'exact')
        """,
        {"report_id": report_id},
    )
    after = build_roster_features(conn, 2, AS_OF, "12h")
    assert _vector(before, 10, "pts") == _vector(after, 10, "pts")
    late = build_roster_features(conn, 2, leaked_stamp, "12h")
    assert _vector(late, 10, "pts") != _vector(after, 10, "pts")
