"""Prediction writer scores the dated active roster plus lined players."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from db.constants import MARKETS
from snapshot_db import admin_url, conn, migrated_database, model_bundles
from test_snapshot_predictions import (
    TIP,
    VISIBLE,
    _as_of,
    _box,
    _game,
    _line,
    _player,
    _register_all,
    _rows,
    _team,
    _write,
)

_FIXTURES = (admin_url, conn, migrated_database, model_bundles)

PRIOR_TIP = TIP - timedelta(days=20)
OLD_TIP = TIP.replace(year=2021, month=5, day=3)
OLD_VISIBLE = OLD_TIP + timedelta(days=1)


def _seed_clubs(conn: object) -> None:
    _team(conn, 1, "HOM")
    _team(conn, 2, "AWY")
    _team(conn, 3, "OUT")
    _player(conn, 10, 1, "Home")
    _player(conn, 11, 2, "Away")
    _game(conn, 1, PRIOR_TIP, home=1, away=2)
    _box(conn, 1, 10, VISIBLE, pts=10)
    _box(conn, 1, 11, VISIBLE, pts=8)
    _game(conn, 100, TIP)


def _injury(conn: object, player_id: int, team_id: int, name: str, published_at: datetime) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO injury_reports (url, published_at_et, sha256, s3_key, parse_status)
        VALUES (%(url)s, %(stamp)s, %(sha)s, 'report.pdf', 'ok')
        """,
        {
            "url": f"https://example.test/{player_id}.pdf",
            "stamp": published_at,
            "sha": f"{player_id:02d}" * 32,
        },
    )
    report_id = conn.execute(  # type: ignore[attr-defined]
        "SELECT report_id FROM injury_reports"
    ).fetchone()["report_id"]
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO injury_report_rows (
            report_id, team_id, player_raw, player_id, status, reason, match_method
        ) VALUES (%(report_id)s, %(team_id)s, %(name)s, %(player_id)s, 'Out', 'rest', 'exact')
        """,
        {"report_id": report_id, "team_id": team_id, "name": name, "player_id": player_id},
    )


def test_writer_excludes_retired_player_still_tagged_to_the_club(
    conn: object, model_bundles: object
) -> None:
    """A teammate whose last box is from a prior season gets no prediction row."""
    _seed_clubs(conn)
    _player(conn, 14, 1, "Retired")
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (9, '2020-21', 'regular', %(tip)s, 'Final', 1, 2, %(stamp)s)
        """,
        {"tip": OLD_TIP, "stamp": OLD_VISIBLE},
    )
    _box(conn, 9, 14, OLD_VISIBLE, pts=12)
    _register_all(conn, model_bundles)
    _write(conn, model_bundles, "12h", _as_of(TIP, "12h") + timedelta(minutes=5))
    players = {row["player_id"] for row in _rows(conn)}
    assert 14 not in players
    assert players == {10, 11}


def test_writer_includes_current_season_players_on_both_clubs(
    conn: object, model_bundles: object
) -> None:
    """Home and away players with a visible current-season box are scored."""
    _seed_clubs(conn)
    _register_all(conn, model_bundles)
    _write(conn, model_bundles, "12h", _as_of(TIP, "12h") + timedelta(minutes=5))
    rows = _rows(conn)
    assert {row["player_id"] for row in rows} == {10, 11}
    assert {row["market"] for row in rows if row["player_id"] == 11} == set(MARKETS)


def test_writer_includes_injury_report_player_with_no_season_box(
    conn: object, model_bundles: object
) -> None:
    """A player listed on the PIT injury report is scored even with no season box."""
    _seed_clubs(conn)
    _player(conn, 15, 2, "Injured")
    as_of = _as_of(TIP, "12h")
    _injury(conn, 15, 2, "Injured Player", as_of - timedelta(hours=1))
    _register_all(conn, model_bundles)
    _write(conn, model_bundles, "12h", as_of + timedelta(minutes=5))
    assert 15 in {row["player_id"] for row in _rows(conn)}


def test_writer_includes_lined_rookie_with_no_season_box(
    conn: object, model_bundles: object
) -> None:
    """A quoted debut or call-up is scored for the markets that have a line."""
    _seed_clubs(conn)
    _player(conn, 16, 3, "Rookie")
    as_of = _as_of(TIP, "12h")
    _line(conn, 100, 16, "pts", "12h", TIP, Decimal("11.5"), as_of - timedelta(minutes=1))
    _register_all(conn, model_bundles)
    _write(conn, model_bundles, "12h", as_of + timedelta(minutes=5))
    rows = [row for row in _rows(conn) if row["player_id"] == 16]
    assert rows
    assert {row["market"] for row in rows} == {"pts"}
    assert rows[0]["line"] == Decimal("11.5")


def test_writer_excludes_player_whose_only_season_box_is_after_as_of(
    conn: object, model_bundles: object
) -> None:
    """A box stamped after the snapshot instant cannot add a candidate."""
    _seed_clubs(conn)
    _player(conn, 17, 2, "Late")
    as_of = _as_of(TIP, "12h")
    _box(conn, 1, 17, as_of + timedelta(minutes=1), pts=9)
    _register_all(conn, model_bundles)
    _write(conn, model_bundles, "12h", as_of + timedelta(minutes=5))
    assert 17 not in {row["player_id"] for row in _rows(conn)}


def test_writer_opening_night_keeps_injury_and_lined_players(
    conn: object, model_bundles: object
) -> None:
    """With no prior season boxes, injury-report and lined players are still scored."""
    _team(conn, 1, "HOM")
    _team(conn, 2, "AWY")
    _player(conn, 10, 1, "Home")
    _player(conn, 11, 2, "Away")
    _player(conn, 15, 1, "Injured")
    _player(conn, 16, 1, "Debut")
    _game(conn, 100, TIP)
    as_of = _as_of(TIP, "12h")
    _injury(conn, 15, 1, "Injured Player", as_of - timedelta(hours=1))
    _line(conn, 100, 16, "pts", "12h", TIP, Decimal("14.5"), as_of - timedelta(minutes=1))
    _register_all(conn, model_bundles)
    _write(conn, model_bundles, "12h", as_of + timedelta(minutes=5))
    players = {row["player_id"] for row in _rows(conn)}
    assert 10 not in players
    assert 11 not in players
    assert players == {15, 16}
