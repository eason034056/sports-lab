"""Dated active-season roster candidates for point-in-time features."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from features import build_roster_features, build_roster_features_for_cutoffs

TIP = datetime(2026, 3, 1, 0, 0, tzinfo=UTC)
AS_OF = TIP - timedelta(hours=12)
PRIOR_TIP = datetime(2026, 2, 10, 0, 0, tzinfo=UTC)
OLD_TIP = datetime(2021, 5, 3, 0, 0, tzinfo=UTC)
VISIBLE = datetime(2026, 2, 1, 0, 0, tzinfo=UTC)
OLD_VISIBLE = datetime(2021, 5, 4, 0, 0, tzinfo=UTC)
SEASON = "2025-26"


def _teams(conn: object) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO teams (team_id, abbreviation, full_name)
        VALUES (1, 'HOM', 'Home'), (2, 'AWY', 'Away'), (3, 'OUT', 'Outside')
        """
    )


def _player(conn: object, player_id: int, team_id: int, name: str) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, team_id)
        VALUES (%(player_id)s, %(name)s, 'Player', %(full)s, %(team_id)s)
        """,
        {"player_id": player_id, "name": name, "full": f"{name} Player", "team_id": team_id},
    )


def _game(
    conn: object,
    game_id: int,
    tip: datetime,
    *,
    home: int,
    away: int,
    stamp: datetime,
    season: str = SEASON,
) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (
            %(game_id)s, %(season)s, 'regular', %(tip)s, 'scheduled',
            %(home)s, %(away)s, %(stamp)s
        )
        """,
        {
            "game_id": game_id,
            "season": season,
            "tip": tip,
            "home": home,
            "away": away,
            "stamp": stamp,
        },
    )


def _box(
    conn: object,
    game_id: int,
    player_id: int,
    stamp: datetime,
    *,
    pts: float = 10,
) -> None:
    game_date = conn.execute(  # type: ignore[attr-defined]
        "SELECT game_date_et FROM games WHERE game_id = %(game_id)s",
        {"game_id": game_id},
    ).fetchone()["game_date_et"]
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO player_game_stats (
            game_id, player_id, game_date_et, starter, "min",
            pts, reb, ast, fg3m, stl, blk, available_at, team_id
        ) VALUES (
            %(game_id)s, %(player_id)s, %(game_date)s, TRUE, 30,
            %(pts)s, 4, 3, 1, 1, 0, %(stamp)s,
            (SELECT team_id FROM players WHERE player_id = %(player_id)s)
        )
        """,
        {
            "game_id": game_id,
            "player_id": player_id,
            "game_date": game_date,
            "pts": pts,
            "stamp": stamp,
        },
    )


def _line(
    conn: object,
    game_id: int,
    player_id: int,
    stamp: datetime,
    *,
    point: str = "12h",
) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO odds_median (
            game_id, player_id, market, snapshot_point, tip_utc, line,
            book_count, bdl_overlap_book_count, vendors, available_at
        ) VALUES (
            %(game_id)s, %(player_id)s, 'pts', %(point)s, %(tip)s, 19.5,
            2, 2, %(vendors)s, %(stamp)s
        )
        """,
        {
            "game_id": game_id,
            "player_id": player_id,
            "point": point,
            "tip": TIP,
            "vendors": ["book_a", "book_b"],
            "stamp": stamp,
        },
    )


def _injury(
    conn: object,
    *,
    published_at: datetime,
    team_id: int,
    player_id: int,
    name: str,
    status: str = "Out",
) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO injury_reports (url, published_at_et, sha256, s3_key, parse_status)
        VALUES (%(url)s, %(stamp)s, %(sha)s, %(key)s, 'ok')
        """,
        {
            "url": f"https://example.test/{player_id}-{published_at.isoformat()}.pdf",
            "stamp": published_at,
            "sha": f"{player_id:02d}" * 32,
            "key": f"{player_id}.pdf",
        },
    )
    report_id = conn.execute(  # type: ignore[attr-defined]
        "SELECT report_id FROM injury_reports ORDER BY report_id DESC LIMIT 1"
    ).fetchone()["report_id"]
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO injury_report_rows (
            report_id, team_id, player_raw, player_id, status, reason, match_method
        ) VALUES (%(report_id)s, %(team_id)s, %(name)s, %(player_id)s, %(status)s, 'rest', 'exact')
        """,
        {
            "report_id": report_id,
            "team_id": team_id,
            "name": name,
            "player_id": player_id,
            "status": status,
        },
    )


def _ids(rows: object) -> set[int]:
    return {row.player_id for row in rows}  # type: ignore[attr-defined]


def _seed_base(conn: object) -> None:
    _teams(conn)
    _player(conn, 10, 1, "Home")
    _player(conn, 11, 2, "Away")
    _game(conn, 1, PRIOR_TIP, home=1, away=2, stamp=VISIBLE)
    _box(conn, 1, 10, VISIBLE, pts=10)
    _box(conn, 1, 11, VISIBLE, pts=8)
    _game(conn, 2, TIP, home=1, away=2, stamp=VISIBLE)


def test_retired_player_with_only_a_prior_season_box_is_excluded(conn: object) -> None:
    """A current team_id is not enough when the player last played in an earlier season."""
    _seed_base(conn)
    _player(conn, 14, 1, "Retired")
    _game(conn, 9, OLD_TIP, home=1, away=2, stamp=OLD_VISIBLE, season="2020-21")
    _box(conn, 9, 14, OLD_VISIBLE, pts=12)
    roster = build_roster_features(conn, 2, AS_OF, "12h", markets=("pts",))
    assert 14 not in _ids(roster)
    assert _ids(roster) == {10, 11}


def test_current_season_box_visible_at_as_of_is_included(conn: object) -> None:
    """A player who already has a visible box in the target season stays a candidate."""
    _seed_base(conn)
    roster = build_roster_features(conn, 2, AS_OF, "12h", markets=("pts",))
    assert _ids(roster) == {10, 11}


def test_injury_report_player_with_no_season_box_is_included(conn: object) -> None:
    """A matched injury-report row for either club keeps a player with no season box."""
    _seed_base(conn)
    _player(conn, 15, 1, "Injured")
    _injury(
        conn,
        published_at=AS_OF - timedelta(hours=1),
        team_id=1,
        player_id=15,
        name="Injured Player",
    )
    roster = build_roster_features(conn, 2, AS_OF, "12h", markets=("pts",))
    assert 15 in _ids(roster)
    injured = [row for row in roster if row.player_id == 15][0]
    assert injured.features["player_injury_out"] == 1.0


def test_lined_player_with_no_season_box_is_included(conn: object) -> None:
    """A visible median for this game and snapshot keeps a debut or call-up."""
    _seed_base(conn)
    _player(conn, 16, 3, "Rookie")
    _line(conn, 2, 16, AS_OF - timedelta(minutes=5))
    roster = build_roster_features(conn, 2, AS_OF, "12h", markets=("pts",))
    assert 16 in _ids(roster)


def test_box_published_after_as_of_does_not_admit_the_player(conn: object) -> None:
    """A current-season box with available_at after as_of cannot add a candidate."""
    _seed_base(conn)
    _player(conn, 17, 2, "Late")
    leaked = AS_OF + timedelta(minutes=1)
    _box(conn, 1, 17, leaked, pts=9)
    roster = build_roster_features(conn, 2, AS_OF, "12h", markets=("pts",))
    assert 17 not in _ids(roster)
    later = build_roster_features(conn, 2, leaked, "12h", markets=("pts",))
    assert 17 in _ids(later)


def test_opening_night_keeps_injury_and_lined_players_without_season_boxes(conn: object) -> None:
    """A new season with no prior boxes still scores injury-report and lined players."""
    _teams(conn)
    _player(conn, 10, 1, "Home")
    _player(conn, 11, 2, "Away")
    _player(conn, 15, 1, "Injured")
    _player(conn, 16, 1, "Debut")
    _game(conn, 2, TIP, home=1, away=2, stamp=VISIBLE)
    _injury(
        conn,
        published_at=AS_OF - timedelta(hours=1),
        team_id=1,
        player_id=15,
        name="Injured Player",
    )
    _line(conn, 2, 16, AS_OF - timedelta(minutes=5))
    roster = build_roster_features(conn, 2, AS_OF, "12h", markets=("pts",))
    assert _ids(roster) == {15, 16}


def test_batched_cutoffs_use_the_same_active_candidate_rule(conn: object) -> None:
    """The cutoff walker drops a retired teammate the same way the per-game builder does."""
    _seed_base(conn)
    _player(conn, 14, 1, "Retired")
    _game(conn, 9, OLD_TIP, home=1, away=2, stamp=OLD_VISIBLE, season="2020-21")
    _box(conn, 9, 14, OLD_VISIBLE, pts=12)
    single = build_roster_features(conn, 2, AS_OF, "12h", markets=("pts",))
    batched = build_roster_features_for_cutoffs(conn, ((2, AS_OF, "12h"),), markets=("pts",))
    assert _ids(single) == {10, 11}
    assert _ids(batched) == {10, 11}
